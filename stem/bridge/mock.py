"""In-memory Ardour session emulator.

Lets the whole agent stack (tools, validation, undo, CLI) run end-to-end
with no Ardour installed. Mirrors the semantics the real bridge must honor,
including per-action undo.
"""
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
        return True

    # ---- read ----
    def get_session_overview(self) -> SessionOverview:
        return SessionOverview(
            name=self.name, tempo=self.tempo, meter=self.meter,
            sample_rate=self.sample_rate,
            tracks=list(self.tracks.values()),
            markers=list(self.markers),
            playhead_seconds=self.playhead,
        )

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
        action_id = self._checkpoint()
        # Same rule as the Ardour bridge: a note on the same pitch and tick
        # as another (already on the track, or earlier in this call; any
        # channel) replaces it, so nothing is sounded twice at once.
        def onset(n):
            return (n.pitch, round(n.start_beat * 1920))
        incoming = {}
        for n in notes:
            shifted = MidiNote(pitch=n.pitch, start_beat=n.start_beat + start_beat,
                               length_beats=n.length_beats, velocity=n.velocity,
                               channel=n.channel)
            incoming[onset(shifted)] = shifted
        kept = [n for n in self.notes[track_id] if onset(n) not in incoming]
        self.last_insert = {
            "replaced_same_onset": len(self.notes[track_id]) - len(kept),
            "duplicates_in_call": len(notes) - len(incoming)}
        self.notes[track_id] = kept + list(incoming.values())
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

        def in_range(n):
            return n.start_beat >= start_beat and (
                end_beat is None or n.start_beat < end_beat)

        action_id = self._checkpoint()
        kept = [n for n in self.notes[track_id] if not in_range(n)]
        self.notes[track_id] = kept + incoming
        return action_id

    def set_tempo(self, bpm: float) -> str:
        action_id = self._checkpoint()
        self.tempo = bpm
        return action_id

    def set_track_gain(self, track_id: str, gain_db: float) -> str:
        if track_id not in self.tracks:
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
        self.tracks[track_id].gain_db = gain_db
        return action_id

    def set_track_mute(self, track_id: str, muted: bool) -> str:
        if track_id not in self.tracks:
            raise KeyError(f"no such track: {track_id}")
        action_id = self._checkpoint()
        self.tracks[track_id].muted = muted
        return action_id

    def add_marker(self, name: str, position_seconds: float) -> str:
        action_id = self._checkpoint()
        self.markers.append({"name": name, "position": position_seconds})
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
            self.tracks[track_id] = TrackInfo(
                track_id=track_id, name=file_path.rsplit("/", 1)[-1],
                kind="audio")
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
    def _midi_regions(self, track_id: str) -> list:
        """The track's MIDI regions, materialised. The last one grows to
        cover notes written past it (the live bridge grows it on insert),
        sized max(4, end) + 1 beat of headroom like the live bridge."""
        notes = self.notes.get(track_id, [])
        regs = self.regions.get(track_id)
        if not regs:
            if not notes:
                return []
            end = max(n.start_beat + n.length_beats for n in notes)
            # the implicit region's id is fixed, so it is the same id
            # whenever it is materialised (also after an undo)
            regs = [{"start": 0.0, "length": float(max(4.0, end) + 1.0),
                     "id": f"{track_id}/r0"}]
            self.regions[track_id] = regs
        for reg in regs:
            if not reg.get("id"):      # state saved before regions had ids
                reg["id"] = self._new_region_id(track_id)
        regs.sort(key=lambda r: r["start"])
        last = regs[-1]
        tail = [n.start_beat + n.length_beats for n in notes
                if n.start_beat >= last["start"]]
        if tail and max(tail) > last["start"] + last["length"]:
            last["length"] = max(tail) - last["start"] + 1.0
        return regs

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
                "midi_notes": sum(1 for n in self.notes.get(track_id, [])
                                  if self._in_region(n, reg)),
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
            self.notes[track_id].extend(
                MidiNote(n.pitch, n.start_beat + delta, n.length_beats,
                         n.velocity, n.channel) for n in source)
            new_id = self._new_region_id(track_id)
            ids.append(new_id)
            self.regions[track_id].append({"start": at, "length": reg["length"],
                                           "id": new_id})
        self.regions[track_id].sort(key=lambda r: r["start"])
        return {"action_id": action_id, "copies": times,
                "region_id": reg.get("id"), "copy_region_ids": ids,
                "copy_start_beats": starts,
                "end_beat": start + times * reg["length"]}

    # ---- automation ----
    def _lane(self, track_id: str, parameter: str) -> dict:
        return self.automation.get(track_id, {}).get(
            parameter, {"mode": "manual", "points": []})

    def get_automation(self, track_id: str) -> dict:
        if track_id not in self.tracks:
            raise KeyError(f"no such track: {track_id}")
        out = {"track_id": track_id}
        for parameter in AUTOMATION_PARAMETERS:
            lane = self._lane(track_id, parameter)
            out[parameter] = {
                "mode": lane["mode"],
                "unit": "dB" if parameter == "gain" else "-1 left .. +1 right",
                "points": [{"beat": b, "value": v} for b, v in lane["points"]],
            }
        return out

    def write_automation(self, track_id: str, parameter: str, points: list,
                         clear: str = "range", play: bool = True) -> dict:
        if track_id not in self.tracks:
            raise KeyError(f"no such track: {track_id}")
        new = check_automation_points(parameter, points, clear)
        action_id = self._checkpoint()
        lane = copy.deepcopy(self._lane(track_id, parameter))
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
            track = self.tracks[track_id]
            if old and previous_mode != "manual":
                at = self._lane_value(old, self.playhead * self.tempo / 60.0)
                if parameter == "gain":
                    track.gain_db = at
                else:
                    track.pan = at
            value_now = track.gain_db if parameter == "gain" else track.pan
        elif play:
            lane["mode"] = "play"
        self.automation.setdefault(track_id, {})[parameter] = lane
        out = {"action_id": action_id, "parameter": parameter,
               "points_written": len(new),
               "points_removed": len(old) - len(kept),
               "mode": lane["mode"], "previous_mode": previous_mode}
        if value_now is not None:
            out["value_now"] = value_now
        return out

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

    # ---- transport ----
    def transport_play(self) -> None:
        self.playing = True

    def transport_stop(self) -> None:
        self.playing = False

    def locate(self, seconds: float) -> None:
        self.playhead = seconds

    def save_session(self) -> None:
        pass
