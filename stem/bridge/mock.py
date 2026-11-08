"""In-memory Ardour session emulator.

Lets the whole agent stack (tools, validation, undo, CLI) run end-to-end
with no Ardour installed. Mirrors the semantics the real bridge must honor,
including per-action undo.
"""
import os
import uuid
import copy
import dataclasses
from typing import Optional

from .base import (Bridge, MidiNote, TrackInfo, SessionOverview,
                   AUTOMATION_PARAMETERS, check_automation_points)


def _as_note(n) -> MidiNote:
    """Accept a MidiNote or the dict shape the Lua bridge speaks."""
    if isinstance(n, MidiNote):
        return MidiNote(pitch=int(n.pitch), start_beat=float(n.start_beat),
                        length_beats=float(n.length_beats),
                        velocity=int(n.velocity), channel=int(n.channel))
    if isinstance(n, dict):
        return MidiNote(pitch=int(n["pitch"]), start_beat=float(n["start_beat"]),
                        length_beats=float(n["length_beats"]),
                        velocity=int(n.get("velocity", 100)),
                        channel=int(n.get("channel", 0)))
    raise TypeError(f"unsupported note object: {n!r}")


#: a tail poking past its region's end by less than a 16th note is a nudge:
#: it does not grow the region, and the note is trimmed to the region's end
#: (bridge_impl.lua, TAIL_NUDGE_TICKS)
TAIL_NUDGE_BEATS = 0.25
#: an existing note this close (ticks of 1/1920 beat) to a new one on the same
#: pitch is the same hit (bridge_impl.lua, NEAR_ONSET_TICKS)
NEAR_ONSET_TICKS = 40
#: 4/4; a bar is the meter's length in quarter-note beats (beats_per_bar)
BEATS_PER_BAR = 4.0


def beats_per_bar(meter: str) -> float:
    """'3/4' -> 3.0, '6/8' -> 3.0, '5/8' -> 2.5; anything unreadable is 4/4.
    The live bridge reads the same from Ardour's tempo map."""
    try:
        d, n = str(meter).split("/")
        q = float(d) * 4.0 / float(n)
    except Exception:
        return BEATS_PER_BAR
    return q if 0 < q < 64 else BEATS_PER_BAR


def _bar_ceil(beats: float, bpb: float = BEATS_PER_BAR) -> float:
    """Region sizes end on a bar line, like the live bridge's."""
    import math
    return max(bpb, math.ceil(beats / bpb - 1e-9) * bpb)


def _needed_end(n, base: float, length: float) -> float:
    """Where note n needs a region starting at `base`, `length` beats long,
    to end (beats from its start)."""
    s = n.start_beat - base
    e = s + n.length_beats
    if s < length and length < e < length + TAIL_NUDGE_BEATS:
        return length
    return e


def _needed_end_new(n, bpb: float = BEATS_PER_BAR) -> float:
    """The same for a region about to be made (it will end on a bar line)."""
    import math
    e = n.start_beat + n.length_beats
    line = math.floor(e / bpb) * bpb
    if n.start_beat < line:
        return _needed_end(n, 0.0, line)
    return e


#: effect plugins the mock session "has installed": the ones Stem's mixing
#: tools reach for on a Debian/Ubuntu Ardour (calf-plugins, x42-plugins,
#: dragonfly-reverb) plus Ardour's own, with their real parameter ranges
VOCODER_URI = "http://calf.sourceforge.net/plugins/Vocoder"
MOCK_EFFECTS = {
    VOCODER_URI: {
        "name": "Calf Vocoder", "creator": "Calf Studio Gear", "category": "Filter Plugin",
        "params": [("Bands", 0.0, 4.0, 2.0, False), ("High-Q", 0.0, 1.0, 0.0, False),
                   ("Attack", 0.1, 500.0, 5.0, True), ("Release", 0.1, 5000.0, 50.0, True),
                   ("Isolation", 2.0, 9.0, 4.0, False), ("Carrier In", 0.015625, 64.0, 1.0, False),
                   ("Modulator In", 0.015625, 64.0, 1.0, False), ("Out", 0.015625, 64.0, 1.0, False),
                   ("Carrier", 0.0, 16.0, 0.0, False), ("Modulator", 0.0, 16.0, 0.0, False),
                   ("Processed", 1.5849e-05, 16.0, 1.0, False)]},
    "http://calf.sourceforge.net/plugins/Filter": {
        "name": "Calf Filter", "creator": "Calf Studio Gear", "category": "Filter Plugin",
        "params": [("Frequency", 10.0, 20000.0, 2000.0, True), ("Resonance", 0.707, 32.0, 0.707, False),
                   ("Mode", 0.0, 12.0, 0.0, False), ("Inertia", 5.0, 100.0, 20.0, True)]},
    "http://gareus.org/oss/lv2/balance": {
        "name": "Stereo Balance Control", "creator": "Robin Gareus", "category": "Spatial Plugin",
        "params": [("Trim/Gain [dB]", -20.0, 20.0, 0.0, False), ("Balance L/R", -1.0, 1.0, 0.0, False),
                   ("Channel Assignment", 0.0, 7.0, 0.0, False)]},
    # ACE EQ with the parameters Ardour 9.8 reported live (2026-11-04)
    "urn:ardour:a-eq": {
        "name": "ACE EQ", "creator": "Ardour Community", "category": "EQ Plugin",
        "params": [("Frequency L", 20.0, 20000.0, 160.0, True), ("Gain L", -20.0, 20.0, 0.0, False),
                   ("Frequency 1", 20.0, 20000.0, 300.0, True), ("Gain 1", -20.0, 20.0, 0.0, False),
                   ("Bandwidth 1", 0.1, 4.0, 1.0, False),
                   ("Frequency 2", 20.0, 20000.0, 1000.0, True), ("Gain 2", -20.0, 20.0, 0.0, False),
                   ("Bandwidth 2", 0.1, 4.0, 1.0, False),
                   ("Frequency 3", 20.0, 20000.0, 2500.0, True), ("Gain 3", -20.0, 20.0, 0.0, False),
                   ("Bandwidth 3", 0.1, 4.0, 1.0, False),
                   ("Frequency 4", 20.0, 20000.0, 6000.0, True), ("Gain 4", -20.0, 20.0, 0.0, False),
                   ("Bandwidth 4", 0.1, 4.0, 1.0, False),
                   ("Frequency H", 20.0, 20000.0, 9000.0, True), ("Gain H", -20.0, 20.0, 0.0, False),
                   ("Master Gain", -20.0, 20.0, 0.0, False),
                   ("Filter L", 0.0, 1.0, 0.0, False), ("Filter 1", 0.0, 1.0, 0.0, False),
                   ("Filter 2", 0.0, 1.0, 0.0, False), ("Filter 3", 0.0, 1.0, 0.0, False),
                   ("Filter 4", 0.0, 1.0, 0.0, False), ("Filter H", 0.0, 1.0, 0.0, False),
                   ("Enable", 0.0, 1.0, 1.0, False)]},
    "urn:dragonfly:room": {
        "name": "Dragonfly Room Reverb", "creator": "Michael Willis", "category": "Reverb Plugin",
        "params": [("Dry Level", 0.0, 100.0, 80.0, False), ("Late Level", 0.0, 100.0, 20.0, False),
                   ("Size", 8.0, 32.0, 12.0, False), ("Decay", 0.1, 10.0, 0.4, False)]},
    "urn:ardour:a-delay": {
        "name": "ACE Delay", "creator": "Ardour Community", "category": "Delay Plugin",
        "params": [("Sync BPM", 0.0, 1.0, 0.0, False), ("Divisor", 1.0, 48.0, 4.0, False),
                   ("Dry/Wet", 0.0, 100.0, 50.0, False), ("Feedback", 0.0, 100.0, 20.0, False),
                   ("LPF", 20.0, 20000.0, 6000.0, True)]},
    # the producer-move plugins of stem/tools/mixing.py, with the parameter
    # names and ranges Ardour 9.8 reported for them live (2026-10-20)
    "http://calf.sourceforge.net/plugins/Saturator": {
        "name": "Calf Saturator", "creator": "Calf Studio Gear", "category": "Distortion Plugin",
        "params": [("Input Gain", 0.015625, 64.0, 1.0, True), ("Output Gain", 0.015625, 64.0, 1.0, True),
                   ("Mix", 0.0, 1.0, 1.0, False), ("Saturation", 0.1, 10.0, 5.0, True),
                   ("Blend", -10.0, 10.0, 10.0, False), ("Tone", 80.0, 8000.0, 2000.0, True)]},
    # read live on 9.8, 2026-11-08 (the name's typo is Calf's)
    "http://calf.sourceforge.net/plugins/PsyClipper": {
        "name": "Calf Psychoachoustic Clipper", "creator": "Calf Studio Gear", "category": "Dynamics Plugin",
        "params": [("Bypass", 0.0, 1.0, 0.0, False), ("Input Gain", 0.015625, 64.0, 1.0, True),
                   ("Output Gain", 0.015625, 64.0, 1.0, True), ("Clip Level", 0.0625, 1.0, 1.0, False),
                   ("Adaptive Distortion", 0.0, 1.0, 0.5, False), ("Iterations", 0.0, 20.0, 10.0, False),
                   ("Auto-level", 0.0, 1.0, 1.0, False)]},
    "http://zynaddsubfx.sourceforge.net/fx#Distortion": {
        "name": "ZynDistortion", "creator": "ZynAddSubFX", "category": "Distortion Plugin",
        "params": [("L/R Cross", 0.0, 127.0, 35.0, False), ("Drive", 0.0, 127.0, 56.0, False),
                   ("Level", 0.0, 127.0, 70.0, False), ("Type", 0.0, 13.0, 0.0, False),
                   ("Low-Pass Filter", 0.0, 127.0, 96.0, False),
                   ("High-Pass Filter", 0.0, 127.0, 0.0, False)]},
    "urn:ardour:a-comp#stereo": {
        "name": "ACE Compressor (stereo)", "creator": "Ardour Community", "category": "Compressor Plugin",
        "params": [("Attack", 0.1, 100.0, 10.0, True), ("Release", 1.0, 2000.0, 80.0, True),
                   ("Knee", 0.0, 8.0, 0.0, False), ("Ratio", 1.0, 20.0, 4.0, False),
                   ("Threshold", -60.0, 0.0, 0.0, False), ("Makeup", 0.0, 30.0, 0.0, False),
                   ("Sidechain", 0.0, 1.0, 0.0, False), ("Enable", 0.0, 1.0, 1.0, False)]},
    "urn:ardour:a-comp": {
        "name": "ACE Compressor", "creator": "Ardour Community", "category": "Compressor Plugin",
        "params": [("Attack", 0.1, 100.0, 10.0, True), ("Release", 1.0, 2000.0, 80.0, True),
                   ("Knee", 0.0, 8.0, 0.0, False), ("Ratio", 1.0, 20.0, 4.0, False),
                   ("Threshold", -60.0, 0.0, 0.0, False), ("Makeup", 0.0, 30.0, 0.0, False)]},
    "http://gareus.org/oss/lv2/dpl#stereo": {
        "name": "x42-dpl - Digital Peak Limiter Stereo", "creator": "Robin Gareus",
        "category": "Limiter Plugin",
        "params": [("Enable", 0.0, 1.0, 1.0, False), ("Input Gain", -10.0, 30.0, 0.0, False),
                   ("Threshold", -10.0, 0.0, -1.0, False), ("Release Time", 0.001, 1.0, 0.01, True),
                   ("True Peak", 0.0, 1.0, 0.0, False)]},
    "http://calf.sourceforge.net/plugins/Phaser": {
        "name": "Calf Phaser", "creator": "Calf Studio Gear", "category": "Phaser Plugin",
        "params": [("Center Freq", 20.0, 20000.0, 1000.0, True), ("Mod depth", 0.0, 10800.0, 4000.0, False),
                   ("Mod rate", 0.01, 20.0, 0.1, True), ("Feedback", -0.99, 0.99, 0.5, False),
                   ("# Stages", 1.0, 12.0, 6.0, False), ("Amount", 0.0, 4.0, 0.5, False),
                   ("Dry Amount", 0.0, 4.0, 1.0, False)]},
}


class MockBridge(Bridge):
    def __init__(self, name: str = "mock-session", tempo: float = 120.0):
        self.name = name
        self.tempo = tempo
        self.meter = "4/4"
        self.sample_rate = 48000
        self.playhead = 0.0
        self.playing = False
        self.tracks: dict = {}          # track_id -> TrackInfo
        self.notes: dict = {}           # track_id -> list[MidiNote]
        self.audio: dict = {}           # track_id -> list[(path, pos)]
        self.markers: list = []
        # track_id -> [{"start": beat, "length": beats}] once a region has
        # been moved or copied; until then a MIDI track has one implicit
        # region from beat 0 sized like the live bridge sizes it.
        self.regions: dict = {}
        # track_id -> {"gain"|"pan": {"mode": str, "points": [(beat, value)]}}
        # Lanes a track never had automation on are not stored.
        self.automation: dict = {}
        self._undo_stack: list = []     # (action_id, snapshot)
        # Region ids only ever count up (an undo never hands an id out
        # again), like Ardour's PBD::ID.
        self._region_serial = 0
        # Buses, and the Master as on the live bridge: effects, gain and
        # automation address them by name like tracks ("Music", "Master").
        self.buses: dict = {"Master": TrackInfo(track_id="Master", name="Master",
                                                kind="bus", pan=None)}

    def connected(self) -> bool:
        return True

    # ---- snapshots for undo ----
    def _checkpoint(self) -> str:
        action_id = uuid.uuid4().hex[:8]
        state = copy.deepcopy({
            "tempo": self.tempo, "meter": self.meter,
            "tracks": self.tracks, "notes": self.notes,
            "audio": self.audio, "markers": self.markers,
            "regions": self.regions,
            "automation": self.automation,
            "buses": self.buses,
        })
        self._undo_stack.append((action_id, state))
        return action_id

    def undo(self, action_id: Optional[str] = None) -> bool:
        if not self._undo_stack:
            return False
        if action_id is None:
            _, state = self._undo_stack.pop()
        else:
            idx = next((i for i, (a, _) in enumerate(self._undo_stack)
                        if a == action_id), None)
            if idx is None:
                return False
            _, state = self._undo_stack[idx]
            del self._undo_stack[idx:]
        self.tempo = state["tempo"]
        self.meter = state["meter"]
        self.tracks = state["tracks"]
        self.notes = state["notes"]
        self.audio = state["audio"]
        self.markers = state["markers"]
        self.regions = state.get("regions", {})
        self.automation = state.get("automation", {})
        self.buses = state.get("buses", self.buses)
        return True

    # ---- read ----
    def get_session_overview(self) -> SessionOverview:
        return SessionOverview(
            name=self.name, tempo=self.tempo, meter=self.meter,
            sample_rate=self.sample_rate,
            tracks=list(self.tracks.values()),
            markers=list(self.markers),
            playhead_seconds=self.playhead,
            buses=self.get_buses(),
        )

    # ---- buses ----
    def _routes(self) -> dict:
        """Tracks and buses by id (the live bridge finds both by name)."""
        return {**self.tracks, **self.buses}

    def get_buses(self) -> list:
        out = []
        for b in self.buses.values():
            if b.track_id == "Master":
                continue
            out.append({"bus_id": b.track_id, "name": b.name, "gain_db": b.gain_db,
                        "muted": b.muted, "plugins": list(b.plugins),
                        "inputs": [t.track_id for t in self._routes().values()
                                   if (t.output or []) == [b.track_id]],
                        "feeds": list(b.output or ["Master"]),
                        "sends": [dict(s) for s in (b.sends or [])],
                        "sent_from": self._sends_into(b.track_id)})
        return out

    # ---- aux sends (bridge_impl.lua add_send / remove_send) ----
    def _sends_into(self, bus_id: str) -> list:
        out = []
        for t in self._routes().values():
            for s in t.sends or []:
                if s["bus_id"] == bus_id:
                    out.append({"track_id": t.track_id, "level_db": s["level_db"],
                                "placement": s["placement"]})
        return out

    def _send_dest(self, bus_id: str):
        if bus_id == "Master":
            raise ValueError("the Master is not a send target; route_to_bus sends "
                             "a track's output there")
        dest = self._routes().get(bus_id)
        if dest is None:
            raise KeyError(f"no such bus: {bus_id}")
        if dest.kind != "bus":
            raise ValueError(f"{bus_id} is a track, not a bus; sends go to buses")
        return dest

    def _send_sources(self, tracks: list) -> list:
        out = []
        for t in tracks or []:
            if t not in self._routes():
                raise KeyError(f"no such track or bus: {t}")
            if t == "Master":
                raise ValueError("the Master cannot be a send source")
            out.append(self._routes()[t])
        return out

    def add_send(self, tracks: list, bus_id: str, level_db: float,
                 pre_fader: Optional[bool] = None) -> dict:
        import math
        dest = self._send_dest(bus_id)
        members = self._send_sources(tracks)
        if not members:
            raise ValueError("no tracks to send from")
        db = float(level_db)
        if not math.isfinite(db):
            raise ValueError(f"bad level_db: {level_db}")
        if db > 6:
            raise ValueError(f"a send level above +6 dB is refused (got {level_db})")
        for r in members:
            if r.track_id == bus_id:
                raise ValueError("a bus cannot send to itself")
            if r.track_id in (dest.output or []):
                raise ValueError(f"{bus_id} feeds {r.track_id}; a send back would loop")
            lane = self._lane(r.track_id, f"send:{bus_id}")
            if lane["points"] and lane["mode"] == "play" and any(
                    x["bus_id"] == bus_id for x in r.sends or []):
                raise ValueError(
                    f"{r.track_id}'s send to {bus_id} has a level curve playing; change it "
                    "with write_automation (parameter send), or remove the curve (no "
                    "points, clear all) first")
        action_id = self._checkpoint()
        rows = []
        for r in members:
            r.sends = list(r.sends or [])
            have = next((s for s in r.sends if s["bus_id"] == bus_id), None)
            if have is None:
                have = {"bus_id": bus_id, "level_db": round(db, 2), "active": True,
                        "placement": "pre" if pre_fader else "post"}
                r.sends.append(have)
                rows.append({"track_id": r.track_id, "level_db": have["level_db"],
                             "added": True, "placement": have["placement"]})
            else:
                row = {"track_id": r.track_id, "level_db": round(db, 2), "added": False,
                       "placement": have["placement"],
                       "previous_level_db": have["level_db"]}
                if pre_fader is not None and bool(pre_fader) != (have["placement"] == "pre"):
                    row["note"] = (f"the send was already there {have['placement']}-fader; "
                                   "its level changed, its place did not")
                have["level_db"] = round(db, 2)
                rows.append(row)
        return {"action_id": action_id, "bus_id": bus_id, "sends": rows,
                "sent_from": self._sends_into(bus_id)}

    def remove_send(self, tracks: list, bus_id: str) -> dict:
        self._send_dest(bus_id)
        members = self._send_sources(tracks)
        if not members:
            raise ValueError("no tracks named")
        for r in members:
            if not any(s["bus_id"] == bus_id for s in r.sends or []):
                raise ValueError(f"{r.track_id} has no send to {bus_id}")
        action_id = self._checkpoint()
        for r in members:
            r.sends = [s for s in r.sends if s["bus_id"] != bus_id]
            # the send's level curve goes with it (undo brings both back)
            self.automation.get(r.track_id, {}).pop(f"send:{bus_id}", None)
        return {"action_id": action_id, "bus_id": bus_id,
                "tracks": [r.track_id for r in members]}

    def create_bus(self, name: str, tracks: Optional[list] = None) -> dict:
        if not name:
            raise ValueError("a bus needs a name")
        if name in self._routes() or any(t.name == name for t in self._routes().values()):
            raise ValueError(f'a track or bus named "{name}" already exists')
        for t in tracks or []:
            if t not in self._routes():
                raise KeyError(f"no such track or bus: {t}")
            if t == "Master":
                raise ValueError("the Master cannot be routed into a bus")
        action_id = self._checkpoint()
        self.buses[name] = TrackInfo(track_id=name, name=name, kind="bus",
                                     pan=None, output=["Master"])
        for t in tracks or []:
            self._routes()[t].output = [name]
        return {"action_id": action_id, "bus_id": name, "tracks": list(tracks or []),
                "feeds": ["Master"]}

    def route_to_bus(self, tracks: list, bus_id: str) -> dict:
        dest = self._routes().get(bus_id)
        if dest is None:
            raise KeyError(f"no such bus: {bus_id}")
        if dest.kind != "bus":
            raise ValueError(f"{bus_id} is a track, not a bus")
        if not tracks:
            raise ValueError("no tracks to route")
        for t in tracks:
            if t not in self._routes():
                raise KeyError(f"no such track or bus: {t}")
            if t == "Master":
                raise ValueError("the Master cannot be routed")
            if t == bus_id:
                raise ValueError("a bus cannot feed itself")
        action_id = self._checkpoint()
        for t in tracks:
            self._routes()[t].output = [bus_id]
        return {"action_id": action_id, "bus_id": bus_id, "tracks": list(tracks)}

    def get_midi_notes(self, track_id: str) -> list:
        if track_id not in self.tracks:
            raise KeyError(f"no such track: {track_id}")
        notes = self.notes.get(track_id, [])
        if not notes:
            return []
        return [dataclasses.replace(n, region_id=self._region_id_of(track_id, n))
                for n in notes]

    # ---- write ----
    def list_instruments(self) -> list:
        return [
            {"id": "mock.piano", "name": "Studio Piano", "creator": "Stem",
             "category": "Piano", "type": "Mock", "presets": []},
            {"id": "mock.synth", "name": "Poly Synth", "creator": "Stem",
             "category": "Synth", "type": "Mock", "presets": []},
        ]

    def create_midi_track(self, name: str, instrument_id: Optional[str] = None,
                          preset: Optional[str] = None):
        action_id = self._checkpoint()
        track_id = f"trk_{uuid.uuid4().hex[:6]}"
        plugins = []
        if instrument_id:
            plugins.append({"id": instrument_id, "preset": preset})
        self.tracks[track_id] = TrackInfo(
            track_id=track_id, name=name, kind="midi", plugins=plugins)
        self.notes[track_id] = []
        return track_id, action_id

    def insert_midi_notes(self, track_id: str, notes: list,
                          start_beat: float = 0.0) -> str:
        if track_id not in self.tracks:
            raise KeyError(f"no such track: {track_id}")
        if self.tracks[track_id].kind != "midi":
            raise ValueError(f"track {track_id} is not a MIDI track")
        self._refuse_muted(track_id, [n.start_beat + start_beat for n in notes],
                           "insert_midi_notes")
        action_id = self._checkpoint()
        # Same rule as the Ardour bridge: a note on the same pitch and tick
        # as another (already on the track, or earlier in this call; any
        # channel) replaces it, so nothing is sounded twice at once.
        # An existing note within NEAR_ONSET_TICKS of a new one on the same
        # pitch (a humanized hit) is the same hit too; notes in one call are
        # only merged when exactly identical, so a deliberate flam stays.
        def onset(n):
            return (n.pitch, round(n.start_beat * 1920))
        incoming = {}
        for n in notes:
            shifted = MidiNote(pitch=n.pitch, start_beat=n.start_beat + start_beat,
                               length_beats=n.length_beats, velocity=n.velocity,
                               channel=n.channel)
            incoming[onset(shifted)] = shifted
        by_pitch = {}
        for p, t in incoming:
            by_pitch.setdefault(p, []).append(t)
        exact = near = 0
        kept = []
        for n in self.notes[track_id]:
            p, t = onset(n)
            d = min((abs(t - u) for u in by_pitch.get(p, [])), default=None)
            if d is None or d > NEAR_ONSET_TICKS:
                kept.append(n)
            elif d == 0:
                exact += 1
            else:
                near += 1
        self.last_insert = {
            "replaced_same_onset": exact,
            "duplicates_in_call": len(notes) - len(incoming),
            "replaced_near_onset": near}
        self.notes[track_id] = kept + list(incoming.values())
        self.last_insert.update({k: v for k, v in self._room_past_hidden(
            track_id, list(incoming.values())).items() if v})
        self.last_insert["tails_trimmed"] = self._trim_tails(
            track_id, list(incoming.values()))
        return action_id

    def replace_midi_notes(self, track_id: str, notes: list,
                           start_beat: float = 0.0,
                           end_beat: Optional[float] = None) -> str:
        # Everything is checked before the checkpoint, for the reason given in
        # import_audio: a failed call must not leave a phantom undo entry.
        if track_id not in self.tracks:
            raise KeyError(f"no such track: {track_id}")
        if self.tracks[track_id].kind != "midi":
            raise ValueError(f"track {track_id} is not a MIDI track")
        if start_beat < 0:
            raise ValueError(f"start_beat must be >= 0, got {start_beat}")
        if end_beat is not None and end_beat <= start_beat:
            raise ValueError(
                f"end_beat ({end_beat}) must be after start_beat ({start_beat})")
        incoming = [_as_note(n) for n in notes]
        for n in incoming:
            if not 0 <= n.pitch <= 127:
                raise ValueError(f"pitch out of range 0-127: {n.pitch}")
            if not 1 <= n.velocity <= 127:
                raise ValueError(f"velocity out of range 1-127: {n.velocity}")
            if n.start_beat < 0:
                raise ValueError(f"note starts before beat 0: {n.start_beat}")
            if n.length_beats <= 0:
                raise ValueError(f"note length must be > 0: {n.length_beats}")
        self._refuse_muted(track_id, [n.start_beat for n in incoming],
                           "replace_midi_notes")

        def in_range(n):
            return n.start_beat >= start_beat and (
                end_beat is None or n.start_beat < end_beat)

        action_id = self._checkpoint()
        removed = [n for n in self.notes[track_id] if in_range(n)]
        kept = [n for n in self.notes[track_id] if not in_range(n)]
        # a note written back exactly as it was is left as it was (the live
        # bridge cancels the pair), so only changed notes can be trimmed
        def key(n):
            return (n.pitch, round(n.start_beat, 6), round(n.length_beats, 6),
                    n.velocity, n.channel)
        unchanged = {}
        for n in removed:
            unchanged[key(n)] = unchanged.get(key(n), 0) + 1
        changed, written_back = [], []
        for n in incoming:
            if unchanged.get(key(n)):
                unchanged[key(n)] -= 1
                written_back.append(n)
            else:
                changed.append(n)
        # new notes are checked against what is there, the way inserts are
        # (as the live bridge): a note outside the range on the same pitch
        # within NEAR_ONSET_TICKS of a new one is the same hit and goes. The
        # call's own notes are written as given, and notes it writes back
        # unchanged stay (an edit to one of two stacked copies keeps the other).
        def onset(n):
            return (n.pitch, round(n.start_beat * 1920))
        by_pitch = {}
        for n in changed:
            by_pitch.setdefault(n.pitch, []).append(round(n.start_beat * 1920))
        exact = near = 0

        def survives(n):
            nonlocal exact, near
            p, t = onset(n)
            d = min((abs(t - u) for u in by_pitch.get(p, [])), default=None)
            if d is None or d > NEAR_ONSET_TICKS:
                return True
            if d == 0:
                exact += 1
            else:
                near += 1
            return False
        kept = [n for n in kept if survives(n)]
        incoming = written_back + changed
        self.notes[track_id] = kept + incoming
        hidden = {k: v for k, v in self._room_past_hidden(track_id, changed).items() if v}
        self.last_replace = {"tails_trimmed": self._trim_tails(track_id, changed), **hidden,
                             "replaced_same_onset": exact, "replaced_near_onset": near}
        return action_id

    def set_tempo(self, bpm: float) -> str:
        action_id = self._checkpoint()
        self.tempo = bpm
        for m in self.markers:
            if m.get("beat") is not None:
                m["position"] = m["beat"] * 60.0 / bpm
        return action_id

    def set_meter(self, divisions: int, note_value: int) -> str:
        # what the live handler accepts
        if int(divisions) != divisions or not 1 <= divisions <= 32:
            raise ValueError(f"bad meter numerator: {divisions}")
        if note_value not in (2, 4, 8, 16):
            raise ValueError(f"bad meter note value: {note_value} (2, 4, 8 or 16)")
        action_id = self._checkpoint()
        self.meter = f"{int(divisions)}/{int(note_value)}"
        return action_id

    def set_track_gain(self, track_id: str, gain_db: float) -> str:
        if track_id not in self._routes():
            raise KeyError(f"no such track: {track_id}")
        mode = self._lane(track_id, "gain")["mode"]
        if mode in ("play", "touch", "latch"):
            # what the live bridge says (refuse_if_automated): Ardour ignores
            # or overwrites a fixed fader value while the lane plays
            raise RuntimeError(
                f"the fader on {track_id} follows its automation lane (mode: "
                f"{mode.capitalize()}), so Ardour would ignore or overwrite a fixed "
                "value; set that lane to Manual first, or change the curve with "
                "write_automation")
        action_id = self._checkpoint()
        self._routes()[track_id].gain_db = gain_db
        return action_id

    def set_track_mute(self, track_id: str, muted: bool) -> str:
        if track_id not in self._routes():
            raise KeyError(f"no such track: {track_id}")
        action_id = self._checkpoint()
        self._routes()[track_id].muted = muted
        return action_id

    def add_marker(self, name: str, position_seconds: Optional[float] = None,
                   position_beats: Optional[float] = None) -> str:
        # what the live bridge does: a beat goes through the tempo map, and
        # every marker keeps its beat when set_tempo changes the tempo
        if position_beats is None:
            position_beats = (position_seconds or 0.0) * self.tempo / 60.0
        action_id = self._checkpoint()
        beat = round(float(position_beats), 4)
        self.markers.append({"name": name, "position": beat * 60.0 / self.tempo,
                             "beat": beat})
        self.last_marker = {"position": beat * 60.0 / self.tempo, "beat": beat}
        return action_id

    def import_audio(self, track_id: str, file_path: str,
                     position_seconds: float = 0.0) -> str:
        # Validate BEFORE taking the undo checkpoint. A checkpoint pushed by a
        # call that then fails is a phantom undo entry: the user's next undo
        # pops it, reports success, and changes nothing, while the edit they
        # actually wanted reverted stays put. Same family as the Lua
        # add_marker bug (begin_reversible_command before a call that could
        # throw) — never open an undoable operation you might not finish.
        if track_id and track_id not in self.tracks:
            raise KeyError(f"no such track: {track_id}")
        action_id = self._checkpoint()
        if not track_id:
            track_id = f"aud_{uuid.uuid4().hex[:6]}"
            # Like Ardour's import as a new track (seen live on 9.8,
            # 2026-11-01): the track is named after the file without its
            # extension, and a name already in the session gets ".1", ".2"...
            name = os.path.splitext(file_path.rsplit("/", 1)[-1])[0]
            taken = {t.name for t in self.tracks.values()}
            if name in taken:
                n = 1
                while f"{name}.{n}" in taken:
                    n += 1
                name = f"{name}.{n}"
            self.tracks[track_id] = TrackInfo(
                track_id=track_id, name=name, kind="audio")
            self.audio[track_id] = []
        self.audio.setdefault(track_id, []).append((file_path, position_seconds))
        return action_id

    def add_instrument(self, track_id: str) -> dict:
        """Mirrors the Lua add_instrument handler called with journal=true:
        one undo entry when a synth is added, none when the track already
        has an instrument. Validated before the checkpoint."""
        if track_id not in self.tracks:
            raise KeyError(f"no such track: {track_id}")
        track = self.tracks[track_id]
        if track.kind != "midi":
            raise ValueError(f"track {track_id} is not a MIDI track")
        if track.plugins:
            return {"track_id": track_id, "instrument": True, "already": True}
        action_id = self._checkpoint()
        self.tracks[track_id].plugins.append({"id": "mock.synth", "preset": None})
        return {"track_id": track_id, "instrument": True, "added": True,
                "instrument_id": "mock.synth", "action_id": action_id,
                "undoable": True}

    # ---- arrangement ----
    def _room_past_hidden(self, track_id: str, written: list) -> dict:
        """Like the live bridge (hidden_source_limit): the last region does
        not grow over source it hides (the left piece of a split, or a copy
        of one). New notes past its end get a region of their own from its
        end; a written tail running past the end is cut there."""
        # the stored regions, before _midi_regions would grow the last one
        regs = sorted(self.regions.get(track_id) or [], key=lambda r: r["start"])
        out = {"new_region_past_hidden": 0, "tails_cut_at_hidden": 0}
        if not regs or not regs[-1].get("hides_after") or not written:
            return out
        last = regs[-1]
        end = last["start"] + last["length"]
        past = [n for n in written if n.start_beat >= end - 1e-9]
        keep = []
        for n in self.notes[track_id]:
            if (any(n is w for w in written) and n.start_beat < end - 1e-9
                    and n.start_beat >= last["start"] - 1e-9
                    and n.start_beat + n.length_beats > end + 1e-9):
                n = MidiNote(n.pitch, n.start_beat, end - n.start_beat, n.velocity, n.channel)
                out["tails_cut_at_hidden"] += 1
            keep.append(n)
        self.notes[track_id] = keep
        if past:
            bpb = beats_per_bar(self.meter)
            far = max(_needed_end_new(n, bpb) for n in past)
            self.regions[track_id].append({"start": end, "length": _bar_ceil(far - end, bpb),
                                           "id": self._new_region_id(track_id)})
            self.regions[track_id].sort(key=lambda r: r["start"])
            out["new_region_past_hidden"] = 1
        return out

    def _midi_regions(self, track_id: str) -> list:
        """The track's MIDI regions, materialised. Like the live bridge: the
        first region starts on the bar line at or before the earliest note
        (not at beat 0) and ends on a bar line; notes written before every
        region get a region of their own in front, ending no later than the
        first one starts; the last one grows to cover notes written past it."""
        import math
        notes = self.notes.get(track_id, [])
        regs = self.regions.get(track_id)
        bpb = beats_per_bar(self.meter)
        if not regs:
            if not notes:
                return []
            pos = math.floor(min(n.start_beat for n in notes) / bpb + 1e-9) * bpb
            end = max(_needed_end_new(n, bpb) for n in notes)
            # the implicit region's id is fixed, so it is the same id
            # whenever it is materialised (also after an undo)
            # (a track whose regions were all removed gets a fresh id: Ardour
            # never hands an id out twice)
            rid = (self._new_region_id(track_id) if track_id in self.regions
                   else f"{track_id}/r0")
            regs = [{"start": float(pos), "length": _bar_ceil(end - pos, bpb),
                     "id": rid}]
            self.regions[track_id] = regs
        for reg in regs:
            if not reg.get("id"):      # state saved before regions had ids
                reg["id"] = self._new_region_id(track_id)
        regs.sort(key=lambda r: r["start"])
        early = [n for n in notes if n.start_beat < regs[0]["start"] - 1e-9]
        if early:
            pos = math.floor(min(n.start_beat for n in early) / bpb + 1e-9) * bpb
            end = max(_needed_end_new(n, bpb) for n in early)
            length = min(_bar_ceil(end - pos, bpb), regs[0]["start"] - pos)
            regs.insert(0, {"start": float(pos), "length": length,
                            "id": self._new_region_id(track_id)})
        last = regs[-1]
        tail = [_needed_end(n, last["start"], last["length"]) for n in notes
                if n.start_beat >= last["start"]]
        if tail and max(tail) > last["length"] + 1e-9:
            last["length"] = _bar_ceil(max(tail), beats_per_bar(self.meter))
        return regs

    def _trim_tails(self, track_id: str, written: list) -> int:
        """Same rule as the live bridge: a written note whose tail pokes past
        its region's end by less than a 16th is trimmed to end there (the
        region does not grow for it). Returns how many were trimmed."""
        regs = self._midi_regions(track_id)
        ids = {id(n) for n in written}
        trimmed = 0
        out = []
        for n in self.notes[track_id]:
            if id(n) in ids:
                for reg in regs:
                    if self._in_region(n, reg):
                        over = n.start_beat + n.length_beats - (reg["start"] + reg["length"])
                        if 1e-9 < over < TAIL_NUDGE_BEATS:
                            n = MidiNote(n.pitch, n.start_beat,
                                         reg["start"] + reg["length"] - n.start_beat,
                                         n.velocity, n.channel)
                            trimmed += 1
                        break
            out.append(n)
        self.notes[track_id] = out
        return trimmed

    def _check_region(self, track_id: str, region_index: Optional[int],
                      region_id: Optional[str] = None) -> tuple:
        """(region dict, its index now). region_id wins over region_index."""
        if track_id not in self.tracks:
            raise KeyError(f"no such track: {track_id}")
        if self.tracks[track_id].kind != "midi":
            raise ValueError("MockBridge models regions on MIDI tracks only")
        regs = self._midi_regions(track_id)
        if region_id is not None:
            for i, reg in enumerate(regs):
                if reg.get("id") == str(region_id):
                    return reg, i
            raise ValueError(f"no region with id {region_id} on that track (it was "
                             "removed or undone, or it is on another track); "
                             "call list_regions")
        if not regs:
            raise ValueError("that track has no regions")
        if region_index is None:
            raise ValueError("give region_id (from list_regions) or region_index")
        if not isinstance(region_index, int) or region_index < 0 \
                or region_index >= len(regs):
            raise ValueError(f"no region {region_index} on that track "
                             f"(it has {len(regs)}: 0-{len(regs) - 1})")
        return regs[region_index], region_index

    def _new_region_id(self, track_id: str) -> str:
        self._region_serial += 1
        return f"{track_id}/c{self._region_serial}"

    def _region_id_of(self, track_id: str, n: MidiNote) -> Optional[str]:
        for reg in self._midi_regions(track_id):
            if self._in_region(n, reg):
                return reg.get("id")
        return None

    @staticmethod
    def _in_region(n: MidiNote, reg: dict) -> bool:
        return reg["start"] - 1e-9 <= n.start_beat < reg["start"] + reg["length"] - 1e-9

    def get_regions(self, track_id: str) -> list:
        if track_id not in self.tracks:
            raise KeyError(f"no such track: {track_id}")
        if self.tracks[track_id].kind != "midi":
            return []
        out = []
        for i, reg in enumerate(self._midi_regions(track_id)):
            out.append({
                "index": i, "region_id": reg.get("id"), "kind": "midi",
                "name": f"region-{i}",
                "position_beat": reg["start"], "length_beats": reg["length"],
                "end_beat": reg["start"] + reg["length"],
                "midi_notes": (len(reg.get("held", [])) if reg.get("muted") else
                               sum(1 for n in self.notes.get(track_id, [])
                                   if self._in_region(n, reg))),
                "muted": bool(reg.get("muted")),
            })
        return out

    def move_region(self, track_id: str, region_index: Optional[int],
                    to_beat: float, region_id: Optional[str] = None) -> dict:
        reg, index_before = self._check_region(track_id, region_index, region_id)
        if to_beat < 0:
            raise ValueError(f"bad to_beat {to_beat}")
        action_id = self._checkpoint()
        delta = to_beat - reg["start"]
        moved = [n for n in self.notes[track_id] if self._in_region(n, reg)]
        rest = [n for n in self.notes[track_id] if not self._in_region(n, reg)]
        self.notes[track_id] = rest + [
            MidiNote(n.pitch, n.start_beat + delta, n.length_beats, n.velocity,
                     n.channel) for n in moved]
        if reg.get("held"):
            reg["held"] = [MidiNote(n.pitch, n.start_beat + delta, n.length_beats,
                                    n.velocity, n.channel) for n in reg["held"]]
        from_beat = reg["start"]
        reg["start"] = float(to_beat)
        regs = self._midi_regions(track_id)
        return {"action_id": action_id, "moved": True, "from_beat": from_beat,
                "to_beat": float(to_beat), "region_id": reg.get("id"),
                "region_index_before": index_before,
                "region_index_now": next(i for i, g in enumerate(regs) if g is reg)}

    def duplicate_region(self, track_id: str, region_index: Optional[int],
                         times: int = 1, at_beat: Optional[float] = None,
                         region_id: Optional[str] = None) -> dict:
        reg, _ = self._check_region(track_id, region_index, region_id)
        if not isinstance(times, int) or not 1 <= times <= 64:
            raise ValueError(f"times must be a whole number 1-64, got {times}")
        if at_beat is not None and at_beat < 0:
            raise ValueError(f"bad at_beat {at_beat}")
        action_id = self._checkpoint()
        start = reg["start"] + reg["length"] if at_beat is None else float(at_beat)
        source = [n for n in self.notes[track_id] if self._in_region(n, reg)]
        starts, ids = [], []
        for k in range(times):
            at = start + k * reg["length"]
            starts.append(at)
            delta = at - reg["start"]
            new_id = self._new_region_id(track_id)
            ids.append(new_id)
            copy_reg = {"start": at, "length": reg["length"], "id": new_id}
            if reg.get("hides_after"):
                copy_reg["hides_after"] = True     # a copy carries the whole source
            if reg.get("muted"):
                # a copy of a muted region is muted too (Ardour copies the
                # region's properties), its notes held with it
                copy_reg["muted"] = True
                copy_reg["held"] = [MidiNote(n.pitch, n.start_beat + delta, n.length_beats,
                                             n.velocity, n.channel) for n in reg["held"]]
            else:
                self.notes[track_id].extend(
                    MidiNote(n.pitch, n.start_beat + delta, n.length_beats,
                             n.velocity, n.channel) for n in source)
            self.regions[track_id].append(copy_reg)
        self.regions[track_id].sort(key=lambda r: r["start"])
        return {"action_id": action_id, "copies": times,
                "region_id": reg.get("id"), "copy_region_ids": ids,
                "copy_start_beats": starts,
                "end_beat": start + times * reg["length"]}

    # ---- one region: mute, remove, split ----
    # A muted region keeps its notes "held" in the region itself, out of
    # self.notes: like the live bridge, get_midi_notes leaves them out and
    # edits do not touch them; unmuting puts them back.
    def _refuse_muted(self, track_id: str, beats: list, what: str) -> None:
        regs = self.regions.get(track_id) or []
        for i, b in enumerate(beats):
            for reg in regs:
                if reg.get("muted") and reg["start"] - 1e-9 <= b < reg["start"] + reg["length"] - 1e-9:
                    raise ValueError(
                        f"{what}: note {i + 1} at beat {b:g} would land in a muted region on "
                        f"{track_id}, where Ardour plays nothing; unmute that region first "
                        "(set_region_muted with muted false), or place the note somewhere else")

    def set_region_muted(self, track_id: str, region_index: Optional[int],
                         muted: bool = True, region_id: Optional[str] = None) -> dict:
        reg, _ = self._check_region(track_id, region_index, region_id)
        span = {"region_id": reg.get("id"), "muted": bool(muted),
                "from_beat": reg["start"], "to_beat": reg["start"] + reg["length"]}
        if bool(reg.get("muted")) == bool(muted):
            return {"action_id": self._checkpoint(), "changed": False, **span}
        action_id = self._checkpoint()
        if muted:
            held = [n for n in self.notes[track_id] if self._in_region(n, reg)]
            self.notes[track_id] = [n for n in self.notes[track_id]
                                    if not self._in_region(n, reg)]
            reg["muted"], reg["held"] = True, held
        else:
            self.notes[track_id].extend(reg.pop("held", []))
            reg["muted"] = False
        return {"action_id": action_id, "changed": True,
                "notes": len(reg.get("held", [])) if muted else
                sum(1 for n in self.notes[track_id] if self._in_region(n, reg)),
                **span}

    def remove_region(self, track_id: str, region_index: Optional[int],
                      region_id: Optional[str] = None) -> dict:
        reg, _ = self._check_region(track_id, region_index, region_id)
        action_id = self._checkpoint()
        gone = (len(reg.get("held", [])) if reg.get("muted") else
                sum(1 for n in self.notes[track_id] if self._in_region(n, reg)))
        if not reg.get("muted"):
            self.notes[track_id] = [n for n in self.notes[track_id]
                                    if not self._in_region(n, reg)]
        self.regions[track_id] = [g for g in self.regions[track_id] if g is not reg]
        return {"action_id": action_id, "removed": True, "region_id": reg.get("id"),
                "from_beat": reg["start"], "to_beat": reg["start"] + reg["length"],
                "notes_removed": gone, "regions_left": len(self.regions[track_id])}

    def split_region(self, track_id: str, region_index: Optional[int],
                     at_beat: float, region_id: Optional[str] = None) -> dict:
        reg, _ = self._check_region(track_id, region_index, region_id)
        start, end = reg["start"], reg["start"] + reg["length"]
        if not start + 1e-6 < at_beat < end - 1e-6:
            raise ValueError(f"beat {at_beat:g} is not inside that region (it runs "
                             f"from beat {start:g} to {end:g})")
        action_id = self._checkpoint()
        # the pieces read one MIDI source in Ardour, so the left one has
        # notes past its end that it does not show (see _room_past_hidden)
        left = {"start": start, "length": at_beat - start, "id": self._new_region_id(track_id),
                "hides_after": True}
        right = {"start": float(at_beat), "length": end - at_beat,
                 "id": self._new_region_id(track_id)}
        if reg.get("muted"):
            for piece in (left, right):
                piece["muted"] = True
                piece["held"] = [n for n in reg["held"] if self._in_region(n, piece)]
        regs = [g for g in self.regions[track_id] if g is not reg] + [left, right]
        regs.sort(key=lambda r: r["start"])
        self.regions[track_id] = regs
        return {"action_id": action_id, "region_id": reg.get("id"), "at_beat": float(at_beat),
                "new_region_ids": [left["id"], right["id"]],
                "pieces": [{"region_id": left["id"], "from_beat": start, "to_beat": float(at_beat)},
                           {"region_id": right["id"], "from_beat": float(at_beat), "to_beat": end}]}

    # ---- automation ----
    def _lane(self, track_id: str, parameter: str) -> dict:
        return self.automation.get(track_id, {}).get(
            parameter, {"mode": "manual", "points": []})

    def get_automation(self, track_id: str) -> dict:
        if track_id not in self._routes():
            raise KeyError(f"no such track: {track_id}")
        out = {"track_id": track_id}
        for parameter in AUTOMATION_PARAMETERS:
            lane = self._lane(track_id, parameter)
            out[parameter] = {
                "mode": lane["mode"],
                "unit": "dB" if parameter == "gain" else "-1 left .. +1 right",
                "points": [{"beat": b, "value": v} for b, v in lane["points"]],
            }
        plugins, values = [], []
        for key, lane in sorted(self.automation.get(track_id, {}).items()):
            if not key.startswith("plugin:") or not lane["points"]:
                continue
            _, idx, name = key.split(":", 2)
            p = self._routes()[track_id].plugins[int(idx)]
            plugins.append({"plugin": p.get("name"), "plugin_index": int(idx),
                            "parameter": name, "mode": lane["mode"],
                            "points": [{"beat": b, "value": v} for b, v in lane["points"]]})
        for i, p in enumerate(self._routes()[track_id].plugins):
            for name, spec in (p.get("params") or {}).items():
                values.append(f"{i}:{name}={spec['value']:.5g}")
        out["plugins"] = plugins
        out["plugin_values"] = values
        # each aux send's level lane, as the Ardour bridge reads it
        for snd in self._routes()[track_id].sends or []:
            lane = self._lane(track_id, f"send:{snd['bus_id']}")
            out[f"send {snd['bus_id']}"] = {
                "mode": lane["mode"], "unit": "dB", "bus_id": snd["bus_id"],
                "points": [{"beat": b, "value": v} for b, v in lane["points"]]}
        return out

    def write_automation(self, track_id: str, parameter: str, points: list,
                         clear: str = "range", play: bool = True,
                         plugin=None, plugin_parameter=None, bus_id=None) -> dict:
        if track_id not in self._routes():
            raise KeyError(f"no such track: {track_id}")
        new = check_automation_points(parameter, points, clear)
        if parameter == "plugin":
            return self._write_plugin_lane(track_id, plugin, plugin_parameter,
                                           new, clear, play)
        key = parameter
        if parameter == "send":
            if not bus_id:
                raise ValueError("a send curve needs bus_id (the bus the send goes to)")
            self._send_dest(bus_id)
            if not any(x["bus_id"] == bus_id for x in self._routes()[track_id].sends or []):
                raise ValueError(f"{track_id} has no send to {bus_id}; add_send first")
            key = f"send:{bus_id}"
        action_id = self._checkpoint()
        lane = copy.deepcopy(self._lane(track_id, key))
        previous_mode = lane["mode"]
        old = lane["points"]
        if clear == "all":
            kept = []
        elif clear == "range":
            lo, hi = new[0][0], new[-1][0]
            kept = [(b, v) for b, v in old if not lo - 1e-9 <= b <= hi + 1e-9]
        else:
            beats = {round(b, 6) for b, _ in new}
            kept = [(b, v) for b, v in old if round(b, 6) not in beats]
        lane["points"] = sorted(kept + new)
        value_now = None
        if not new and clear == "all":
            lane["mode"] = "manual"
            # like Ardour: the control stays where the old curve had it at
            # the playhead
            track = self._routes()[track_id]
            snd = (next(x for x in track.sends if x["bus_id"] == bus_id)
                   if parameter == "send" else None)
            if old and previous_mode != "manual":
                at = self._lane_value(old, self.playhead * self.tempo / 60.0)
                if snd is not None:
                    snd["level_db"] = round(at, 2)
                elif parameter == "gain":
                    track.gain_db = at
                else:
                    track.pan = at
            value_now = (snd["level_db"] if snd is not None else
                         track.gain_db if parameter == "gain" else track.pan)
        elif play:
            lane["mode"] = "play"
        self.automation.setdefault(track_id, {})[key] = lane
        out = {"action_id": action_id, "parameter": parameter,
               **({"bus_id": bus_id} if parameter == "send" else {}),
               "points_written": len(new),
               "points_removed": len(old) - len(kept),
               "mode": lane["mode"], "previous_mode": previous_mode}
        if value_now is not None:
            out["value_now"] = value_now
        return out

    def _write_plugin_lane(self, track_id, plugin, plugin_parameter, new,
                           clear, play) -> dict:
        if plugin is None or plugin_parameter is None:
            raise ValueError("a plugin curve needs plugin and plugin_parameter")
        i, p = self._find_plugin(track_id, plugin)
        name = self._find_param(p, plugin_parameter)
        spec = p["params"][name]
        for b, v in new:
            if not spec["min"] - 1e-6 <= v <= spec["max"] + 1e-6:
                raise ValueError(f"{name} runs {spec['min']:g} to {spec['max']:g}, got {v:g}")
        action_id = self._checkpoint()
        key = f"plugin:{i}:{name}"
        lanes = self.automation.setdefault(track_id, {})
        lane = copy.deepcopy(lanes.get(key) or {"mode": "manual", "points": []})
        previous_mode, old = lane["mode"], lane["points"]
        if clear == "all":
            kept = []
        elif clear == "range":
            lo, hi = new[0][0], new[-1][0]
            kept = [(b, v) for b, v in old if not lo - 1e-9 <= b <= hi + 1e-9]
        else:
            beats = {round(b, 6) for b, _ in new}
            kept = [(b, v) for b, v in old if round(b, 6) not in beats]
        lane["points"] = sorted(kept + new)
        if not new:
            lane["mode"] = "manual"
        elif play:
            lane["mode"] = "play"
        lanes[key] = lane
        return {"action_id": action_id, "parameter": "plugin", "plugin": p["name"],
                "plugin_index": i, "plugin_parameter": name,
                "points_written": len(new), "points_removed": len(old) - len(kept),
                "lane_points": len(lane["points"]),
                "mode": lane["mode"], "previous_mode": previous_mode}

    @staticmethod
    def _lane_value(points: list, beat: float) -> float:
        """A lane's value at a beat: held before the first point and after
        the last, a straight line in between."""
        pts = sorted(points)
        if beat <= pts[0][0]:
            return pts[0][1]
        for (b0, v0), (b1, v1) in zip(pts, pts[1:]):
            if b0 <= beat <= b1:
                return v0 if b1 == b0 else v0 + (v1 - v0) * (beat - b0) / (b1 - b0)
        return pts[-1][1]


    # ---- effect plugins ----
    def list_effects(self) -> list:
        return [{"id": k, "name": v["name"], "creator": v["creator"],
                 "category": v["category"], "type": "LV2", "presets": 0}
                for k, v in sorted(MOCK_EFFECTS.items(), key=lambda kv: kv[1]["name"])]

    @staticmethod
    def _plugin_entry(p: dict, index: int, with_params: bool) -> dict:
        out = {"index": index, "name": p.get("name") or p.get("id"),
               "id": p.get("id"), "instrument": not p.get("effect", False),
               "active": True}
        if with_params and p.get("params"):
            out["parameters"] = [dict(v, name=k) for k, v in p["params"].items()]
        return out

    def _find_plugin(self, track_id: str, plugin):
        plugins = self._routes()[track_id].plugins
        if isinstance(plugin, int) and not isinstance(plugin, bool):
            if not 0 <= plugin < len(plugins):
                raise ValueError(f"{track_id} has {len(plugins)} plugin(s); there is "
                                 f"no plugin {plugin}")
            return plugin, plugins[plugin]
        want = str(plugin).casefold()
        for i, p in enumerate(plugins):
            if str(p.get("name") or p.get("id")).casefold() == want:
                return i, p
        for i, p in enumerate(plugins):
            if want and want in str(p.get("name") or p.get("id")).casefold():
                return i, p
        raise ValueError(f"no plugin {plugin!r} on {track_id}")

    @staticmethod
    def _find_param(p: dict, parameter: str):
        params = p.get("params") or {}
        want = str(parameter).casefold()
        for k in params:
            if k.casefold() == want:
                return k
        for k in params:
            if want and want in k.casefold():
                return k
        raise ValueError(f"no parameter {parameter!r} on {p.get('name')} "
                         f"(it has: {', '.join(params)})")

    def add_effect(self, track_id: str, effect_id: str,
                   preset: Optional[str] = None) -> dict:
        if track_id not in self._routes():
            raise KeyError(f"no such track: {track_id}")
        spec = MOCK_EFFECTS.get(effect_id) or next(
            (v for v in MOCK_EFFECTS.values() if v["name"] == effect_id), None)
        if spec is None:
            raise ValueError(f"no effect plugin {effect_id!r} is installed")
        eid = effect_id if effect_id in MOCK_EFFECTS else next(
            k for k, v in MOCK_EFFECTS.items() if v["name"] == effect_id)
        action_id = self._checkpoint()
        entry = {"id": eid, "name": spec["name"], "effect": True, "preset": preset,
                 "params": {n: {"min": lo, "max": hi, "default": d, "value": d,
                                "logarithmic": log or None}
                            for n, lo, hi, d, log in spec["params"]}}
        plugins = self._routes()[track_id].plugins
        plugins.append(entry)
        return {"action_id": action_id, "track_id": track_id,
                "plugin": self._plugin_entry(entry, len(plugins) - 1, True),
                "preset": preset}

    def add_vocoder(self, track_id: str, modulator_id: str,
                    plugin_id: Optional[str] = None) -> dict:
        """Mirrors the Lua add_vocoder handler: the vocoder goes after the
        carrier's plugins and the modulator's output moves onto its
        side-chain (it feeds nothing else). One undo step."""
        routes = self._routes()
        if track_id not in routes:
            raise KeyError(f"no such track: {track_id}")
        if modulator_id not in routes:
            raise KeyError(f"no such modulator track: {modulator_id}")
        if "Master" in (track_id, modulator_id):
            raise ValueError("the Master cannot be a vocoder's carrier or modulator")
        if track_id == modulator_id:
            raise ValueError("the carrier and the modulator must be different tracks")
        uri = plugin_id or VOCODER_URI
        mod = routes[modulator_id]
        # a carrier that already has a vocoder is not given a second one in
        # series (that silenced the lead): left alone when wired to this
        # modulator, repaired in place when its wiring is broken
        for i, entry in enumerate(routes[track_id].plugins):
            if entry.get("id") != uri:
                continue
            port = f"SC {track_id}/{entry['name']} 1/audio_in 1"
            sc_io = port.rsplit("/", 1)[0]
            others = [n for n, r in routes.items()
                      if n != modulator_id and sc_io in (r.output or [])]
            fed = sc_io in (mod.output or [])
            if not fed and others:
                raise ValueError(f"{track_id} already has {entry['name']}, fed by "
                                 f"{', '.join(others)}; undo that one or use another "
                                 f"carrier track for {modulator_id}")
            leaks = [o for o in (mod.output or ["Master"]) if o != sc_io]
            base = {"track_id": track_id, "modulator_id": modulator_id,
                    "plugin": self._plugin_entry(entry, i, False),
                    "sidechain_port": port, "modulator_pins": [0, 1, 2, 2]}
            if fed and not leaks and entry.get("sidechain") == modulator_id:
                return {**base, "action_id": None, "already_wired": True,
                        "undoable": False, "modulator_feeds": [sc_io], "repaired": []}
            fixed = []
            if entry.get("sidechain") is None:
                fixed.append("side-chain input added")
            if not fed:
                fixed.append(f"{modulator_id} reconnected to the side-chain")
            if leaks:
                fixed.append(f"{modulator_id} taken off {', '.join(leaks)}")
            action_id = self._checkpoint()
            routes = self._routes()
            routes[track_id].plugins[i]["sidechain"] = modulator_id
            routes[modulator_id].output = [sc_io]
            return {**base, "action_id": action_id, "undoable": True,
                    "repaired": fixed, "modulator_feeds": [sc_io]}
        if uri not in MOCK_EFFECTS:
            raise ValueError("no vocoder plugin is installed")
        before = list(mod.output or ["Master"])
        r = self.add_effect(track_id, uri)   # takes the one checkpoint
        entry = routes[track_id].plugins[-1]
        port = f"SC {track_id}/{entry['name']} 1/audio_in 1"
        entry["sidechain"] = modulator_id
        mod.output = [port.rsplit("/", 1)[0]]
        return {"action_id": r["action_id"], "track_id": track_id,
                "modulator_id": modulator_id, "plugin": r["plugin"],
                "sidechain_port": port, "modulator_pins": [0, 1, 2, 2],
                "modulator_feeds": list(mod.output), "modulator_fed_before": before}

    def get_plugins(self, track_id: str, plugin=None,
                    parameters: bool = False) -> dict:
        if track_id not in self._routes():
            raise KeyError(f"no such track: {track_id}")
        if plugin is not None:
            i, p = self._find_plugin(track_id, plugin)
            return {"track_id": track_id, "plugins": [self._plugin_entry(p, i, True)]}
        return {"track_id": track_id,
                "plugins": [self._plugin_entry(p, i, parameters)
                            for i, p in enumerate(self._routes()[track_id].plugins)]}

    # Presets the mock's instruments list (Surge XT: Stem's role presets).
    MOCK_INSTRUMENT_PRESETS = {
        "mock.piano": ["Grand", "Felt Piano", "Bright Grand"],
        "mock.synth": ["Init", "Warm Pad", "Saw Lead"],
    }

    def _instrument_presets(self, plugin_id) -> list:
        if plugin_id in self.MOCK_INSTRUMENT_PRESETS:
            return list(self.MOCK_INSTRUMENT_PRESETS[plugin_id])
        from .. import surge
        if plugin_id == surge.SURGE_URI:
            return [lab for _r, _p, lab in surge.presets()]
        return []

    def set_instrument_preset(self, track_id: str, preset: str,
                              plugin=None) -> dict:
        if track_id not in self._routes():
            raise KeyError(f"no such track: {track_id}")
        plugins = self._routes()[track_id].plugins
        if plugin is not None:
            i, p = self._find_plugin(track_id, plugin)
        else:
            found = [(i, p) for i, p in enumerate(plugins) if not p.get("effect")]
            if not found:
                raise ValueError(f"{track_id} has no instrument plugin; name one with plugin")
            i, p = found[0]
        labels = self._instrument_presets(p.get("id"))
        hit = match_preset_label(labels, str(preset))
        if not hit:
            raise ValueError(f"no preset {preset!r} on {p.get('name') or p.get('id')} "
                             f"(it has {len(labels)}: {', '.join(labels[:40]) or 'none listed'})")
        before = p.get("preset") or None
        action_id = self._checkpoint()
        # a new dict: the overview hands out these entries, so a reader holding
        # the old one (verification's "before") keeps the old preset
        self._routes()[track_id].plugins[i] = dict(p, preset=hit)
        return {"action_id": action_id, "plugin": p.get("name") or p.get("id"),
                "plugin_index": i, "preset": hit, "previous": before,
                "undoable": True}

    def set_plugin_parameter(self, track_id: str, plugin, parameter: str,
                             value: float) -> dict:
        if track_id not in self._routes():
            raise KeyError(f"no such track: {track_id}")
        i, p = self._find_plugin(track_id, plugin)
        name = self._find_param(p, parameter)
        spec = p["params"][name]
        if not spec["min"] - 1e-6 <= value <= spec["max"] + 1e-6:
            raise ValueError(f"{name} runs {spec['min']:g} to {spec['max']:g}, got {value:g}")
        lane = self.automation.get(track_id, {}).get(f"plugin:{i}:{name}")
        if lane and lane["mode"] == "play" and lane["points"]:
            raise ValueError(f"{name} on {p['name']} plays an automation curve")
        action_id = self._checkpoint()
        p = self._routes()[track_id].plugins[i]
        before = p["params"][name]["value"]
        p["params"][name]["value"] = float(value)
        return {"action_id": action_id, "plugin": p["name"], "plugin_index": i,
                "parameter": name, "previous": before, "value": float(value)}

    # ---- ears ----
    def render_audio(self, start_beat: float, end_beat: float, folder: str,
                     name: str = "stem_render", solo: Optional[list] = None,
                     timeout: float = 600.0) -> dict:
        """Render with Stem's little test synth (stem/ears/mock_render.py)
        to <folder>/<name>.wav. Undo-neutral, like the live export."""
        import os
        from scipy.io import wavfile
        from ..ears import mock_render
        if end_beat <= start_beat:
            raise ValueError("render_audio: the end must come after the start")
        for n in solo or []:
            if n not in self.tracks:
                raise KeyError(f"render_audio: no such track: {n}")
        self.renders = getattr(self, "renders", []) + [
            {"start_beat": start_beat, "end_beat": end_beat, "solo": solo, "name": name}]
        x = mock_render.render(self, start_beat, end_beat, solo)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name + ".wav")
        wavfile.write(path, mock_render.SR, x.astype("float32"))
        return {"ok": True, "file": path, "sample_rate": mock_render.SR,
                "solo": solo, "bytes": os.path.getsize(path)}

    # ---- transport ----
    def transport_play(self, from_start: bool = True) -> None:
        # mirrors handlers.transport_play: LocateRoll to 0 unless from_start=False
        if from_start:
            self.playhead = 0.0
        self.playing = True

    def transport_stop(self) -> None:
        self.playing = False

    def locate(self, seconds: float) -> None:
        self.playhead = seconds

    def save_session(self, snapshot: Optional[str] = None,
                     overwrite: bool = False) -> dict:
        # Mirrors handlers.save_session in bridge_impl.lua: undo-neutral, a
        # snapshot is written beside the current one without switching.
        saved = self.__dict__.setdefault("saved_snapshots", {})
        snap = snapshot or None
        if snap is not None:
            bad = next((c for c in snap if c in "/\\:;"), None)
            if bad:
                raise ValueError(f"a snapshot name cannot contain '{bad}'")
            if snap == self.name:
                snap = None
        name = snap or self.name
        existed = snap is not None and name in saved
        if existed and not overwrite:
            raise ValueError(f"a snapshot named '{snap}' already exists; "
                             "pass overwrite=true to replace it")
        saved[name] = saved.get(name, 0) + 1
        return {"saved": True, "session": self.name, "snapshot": name,
                "current_snapshot": self.name, "is_snapshot": snap is not None,
                "replaced": existed, "file": f"{self.name}/{name}.ardour",
                "undo_entries": len(self._undo_stack)}


def match_preset_label(labels, want: str):
    """The bridge's preset match (bridge_impl.lua match_preset_label): exact,
    then without case, then the patch after "role: " in Stem's "Stem <role>:
    <patch>" Surge presets, then contained."""
    lw = want.lower()
    for rule in (lambda l: l == want, lambda l: l.lower() == lw,
                 lambda l: l.lower().endswith(": " + lw) and len(l) > len(lw) + 1,
                 lambda l: bool(lw) and lw in l.lower()):
        for l in labels:
            if rule(l):
                return l
    return None
