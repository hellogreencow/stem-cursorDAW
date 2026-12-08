"""ArdourBridge — talks to a live Ardour instance.

File-based JSON RPC talks to the stem_bridge.lua command server for session
edits, reads, and transport. Keeping transport on the same acknowledged channel
avoids silent OSC no-ops when Ardour's OSC control surface is disabled.

Undo strategy: each successful mutation is one entry on the Lua bridge's
own undo journal (bridge_impl.lua records the exact inverse, and commits a
named reversible command where Ardour has one), and one entry in
_action_seq here. The two must stay 1:1, so an action is recorded only when
the call succeeded, and undo hands the bridge the id of the entry it expects
to pop. undo(action_id) pops newest-first down to that action and stops at
the first refusal. Plugin changes (add_instrument) are journaled only when
the bridge says so.
"""
import json
import fcntl
import os
import subprocess
import time
import uuid
from pathlib import Path
from typing import Optional

from .base import (Bridge, MidiNote, TrackInfo, SessionOverview,
                   check_automation_points)

STEM_DIR = Path.home() / ".stem"
REQ = STEM_DIR / "request.json"
RESP = STEM_DIR / "response.json"
RPC_LOCK = STEM_DIR / "rpc.lock"

GENERAL_MIDI_PROGRAMS = (
    "Acoustic Grand Piano", "Bright Acoustic Piano", "Electric Grand Piano",
    "Honky-tonk Piano", "Electric Piano 1", "Electric Piano 2",
    "Harpsichord", "Clavinet", "Celesta", "Glockenspiel", "Music Box",
    "Vibraphone", "Marimba", "Xylophone", "Tubular Bells", "Dulcimer",
    "Drawbar Organ", "Percussive Organ", "Rock Organ", "Church Organ",
    "Reed Organ", "Accordion", "Harmonica", "Tango Accordion",
    "Acoustic Guitar (nylon)", "Acoustic Guitar (steel)",
    "Electric Guitar (jazz)", "Electric Guitar (clean)",
    "Electric Guitar (muted)", "Overdriven Guitar", "Distortion Guitar",
    "Guitar Harmonics", "Acoustic Bass", "Electric Bass (finger)",
    "Electric Bass (pick)", "Fretless Bass", "Slap Bass 1", "Slap Bass 2",
    "Synth Bass 1", "Synth Bass 2", "Violin", "Viola", "Cello",
    "Contrabass", "Tremolo Strings", "Pizzicato Strings", "Orchestral Harp",
    "Timpani", "String Ensemble 1", "String Ensemble 2", "Synth Strings 1",
    "Synth Strings 2", "Choir Aahs", "Voice Oohs", "Synth Voice",
    "Orchestra Hit", "Trumpet", "Trombone", "Tuba", "Muted Trumpet",
    "French Horn", "Brass Section", "Synth Brass 1", "Synth Brass 2",
    "Soprano Sax", "Alto Sax", "Tenor Sax", "Baritone Sax", "Oboe",
    "English Horn", "Bassoon", "Clarinet", "Piccolo", "Flute", "Recorder",
    "Pan Flute", "Blown Bottle", "Shakuhachi", "Whistle", "Ocarina",
    "Lead 1 (square)", "Lead 2 (sawtooth)", "Lead 3 (calliope)",
    "Lead 4 (chiff)", "Lead 5 (charang)", "Lead 6 (voice)",
    "Lead 7 (fifths)", "Lead 8 (bass + lead)", "Pad 1 (new age)",
    "Pad 2 (warm)", "Pad 3 (polysynth)", "Pad 4 (choir)", "Pad 5 (bowed)",
    "Pad 6 (metallic)", "Pad 7 (halo)", "Pad 8 (sweep)", "FX 1 (rain)",
    "FX 2 (soundtrack)", "FX 3 (crystal)", "FX 4 (atmosphere)",
    "FX 5 (brightness)", "FX 6 (goblins)", "FX 7 (echoes)",
    "FX 8 (sci-fi)", "Sitar", "Banjo", "Shamisen", "Koto", "Kalimba",
    "Bag Pipe", "Fiddle", "Shanai", "Tinkle Bell", "Agogo", "Steel Drums",
    "Woodblock", "Taiko Drum", "Melodic Tom", "Synth Drum",
    "Reverse Cymbal", "Guitar Fret Noise", "Breath Noise", "Seashore",
    "Bird Tweet", "Telephone Ring", "Helicopter", "Applause", "Gunshot",
)



def _hidden_source_fields(r: dict) -> dict:
    """A region that would have had to grow over notes its MIDI source holds
    but it does not show (the other half of a split, or a trimmed-off part)
    stays its size: new notes past its end get a region of their own, and a
    tail running past it is cut where the region ends (see the Lua handler's
    hidden_source_limit)."""
    return {"new_region_past_hidden": int(r.get("new_region_past_hidden") or 0),
            "tails_cut_at_hidden": int(r.get("tails_cut_at_hidden") or 0)}


def _as_list(v):
    """A Lua array arrives as a list, an empty Lua table as {}; None stays None."""
    if v is None:
        return None
    if isinstance(v, dict):
        return list(v.values())
    return list(v)


def _sends(rows) -> list:
    """Aux sends as the bridge reports them; an empty Lua table arrives
    as {} and a -inf level as a missing level_db."""
    out = []
    for s in _as_list(rows) or []:
        s = dict(s)
        s.setdefault("level_db", None)
        s.pop("silent", None)
        out.append(s)
    return out


def _bus(b: dict) -> dict:
    b = dict(b)
    for k in ("plugins", "inputs", "feeds"):
        b[k] = _as_list(b.get(k)) or []
    # a bridge from before 2026-10-25 reports no sends: leave them out
    # rather than claim there are none
    for k in ("sends", "sent_from"):
        if k in b:
            b[k] = _sends(b.get(k))
    return b

def _epoch_of(action_id: str) -> Optional[str]:
    """The Ardour-run token in a bridge id "stem-<epoch>-<n>" (None for the
    old "stem-<n>" ids and for Stem's own uuids)."""
    parts = str(action_id).split("-")
    if len(parts) == 3 and parts[0] == "stem":
        return parts[1]
    return None


class ArdourBridge(Bridge):
    def __init__(self, osc_host: str = "127.0.0.1", osc_port: int = 3819,
                 rpc_timeout: float = 5.0):
        STEM_DIR.mkdir(exist_ok=True)
        self.rpc_timeout = rpc_timeout
        self._action_seq: list = []  # ordered action_ids for undo mapping

    # ---- RPC plumbing ----
    def _call(self, method: str, args: Optional[dict] = None) -> dict:
        # The transport is a single request/response mailbox. Lock it across
        # threads and processes so web refresh, chat jobs, and CLI diagnostics
        # cannot overwrite one another's request.json.
        with RPC_LOCK.open("a+") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                req_id = uuid.uuid4().hex[:8]
                try:
                    RESP.unlink()
                except FileNotFoundError:
                    pass
                REQ.write_text(json.dumps({"id": req_id, "method": method,
                                           "args": args or {}}))
                deadline = time.time() + self.rpc_timeout
                while time.time() < deadline:
                    if RESP.exists():
                        try:
                            resp = json.loads(RESP.read_text())
                        except json.JSONDecodeError:
                            time.sleep(0.05)
                            continue
                        if resp.get("id") == req_id:
                            if "error" in resp:
                                raise RuntimeError(
                                    f"ardour bridge: {resp['error']}")
                            return resp.get("result", {})
                    time.sleep(0.05)
                raise TimeoutError(
                    f"no response from Ardour bridge for '{method}' — is the "
                    "Stem Agent Bridge Lua script running? "
                    "(Edit > Lua Scripts)")
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def _mutate(self, method: str, args: Optional[dict] = None) -> dict:
        """Run one journaled mutation and return its result.

        Python's _action_seq and the Lua bridge's undo journal must stay 1:1,
        or undo pops the wrong entry. So an action is recorded only when the
        call succeeded: _call raises on a transport-level error, and an
        ``{"error": ...}`` returned as a value (how older bridge_impl.lua
        versions reported failure) is raised here too instead of being
        recorded as an action that never happened."""
        result = self._call(method, args)
        if isinstance(result, dict) and result.get("error"):
            raise RuntimeError(f"ardour bridge: {result['error']}")
        return result

    def _record_action(self, result: Optional[dict] = None) -> str:
        """Record a successful mutation. When the bridge names its journal
        entry (``action_id``), that id is used, so undo can hand it back and
        the bridge can refuse if its journal and ours have drifted."""
        bridge_id = result.get("action_id") if isinstance(result, dict) else None
        action_id = str(bridge_id) if bridge_id else uuid.uuid4().hex[:8]
        if bridge_id:
            self._note_epoch(_epoch_of(action_id))
        self._action_seq.append(action_id)
        if bridge_id:
            if not hasattr(self, "_bridge_ids"):
                self._bridge_ids = set()
            self._bridge_ids.add(action_id)
        return action_id

    # ---- Ardour restarts ----
    # The bridge's undo journal lives inside Ardour and is gone when Ardour
    # is quit and reopened; Stem (the daemon, the web UI) may stay up across
    # that. Bridge ids carry the Ardour run's token ("stem-<epoch>-<n>"), so
    # a new token means every id from the old run is dead: drop them, or
    # undo walks into them and is refused (2026-10-27).
    def _note_epoch(self, epoch: Optional[str]) -> None:
        if not epoch:
            return
        known = getattr(self, "_epoch", None)
        self._epoch = epoch
        if known and known != epoch:
            self._drop_dead_ids(lambda i: _epoch_of(i) != epoch)

    def _drop_dead_ids(self, dead) -> None:
        bridge_ids = getattr(self, "_bridge_ids", set())
        gone = [i for i in self._action_seq if i in bridge_ids and dead(i)]
        if not gone:
            return
        self._action_seq = [i for i in self._action_seq if i not in gone]
        bridge_ids.difference_update(gone)
        if not hasattr(self, "_dead_ids"):
            self._dead_ids = set()
        self._dead_ids.update(gone)

    def _forget_ids_not_on_bridge(self) -> None:
        """The bridge says an id of ours is not in its journal: keep only
        the ids it still holds (a restart emptied it, or it moved on)."""
        try:
            r = self._call("get_undo_journal") or {}
        except (TimeoutError, RuntimeError):
            return
        live = {e.get("action_id") for e in (r.get("entries") or [])
                if isinstance(e, dict)}
        if r.get("epoch"):
            self._epoch = r["epoch"]
        self._drop_dead_ids(lambda i: i not in live)

    RESTART_NOTE = ("that action was made before Ardour was restarted or the "
                    "session reopened; Ardour keeps no record Stem can undo it "
                    "from (Ardour's own undo history was not touched). Actions "
                    "made since the reopen undo normally")

    def connected(self) -> bool:
        try:
            return bool(self._call("ping").get("pong"))
        except (TimeoutError, RuntimeError):
            return False

    # ---- read ----
    def get_session_overview(self) -> SessionOverview:
        r = self._call("get_session_overview")
        tracks = []
        for t in r.get("tracks", []):
            # pan: -1..1, or None when the track has no panner. A bridge from
            # before 2026-10-11 sends no pan, solo or plugins at all; then
            # the old defaults stand (centred, unsoloed, no plugins).
            if "has_panner" in t:
                pan = t.get("pan") if t.get("has_panner") else None
            else:
                pan = t.get("pan", 0.0)
            plugins = t.get("plugins") or []
            if isinstance(plugins, dict):  # an empty Lua table arrives as {}
                plugins = list(plugins.values())
            tracks.append(TrackInfo(track_id=t["track_id"], name=t["name"],
                                    kind=t.get("kind", "audio"),
                                    muted=t.get("muted", False),
                                    soloed=bool(t.get("soloed", False)),
                                    gain_db=t.get("gain_db", 0.0),
                                    pan=pan, plugins=plugins,
                                    output=_as_list(t.get("output")),
                                    # a bridge from before 2026-10-25 sends
                                    # no sends at all: None, not "none"
                                    sends=(_sends(t.get("sends"))
                                           if "sends" in t else None)))
        markers = r.get("markers") or []
        if isinstance(markers, dict):
            markers = list(markers.values())
        return SessionOverview(
            name=r.get("name", "?"), tempo=r.get("tempo", 120.0),
            meter=r.get("meter") or "4/4",
            sample_rate=r.get("sample_rate", 48000),
            tracks=tracks, markers=markers,
            playhead_seconds=r.get("playhead_seconds", 0.0),
            buses=[_bus(b) for b in _as_list(r.get("buses")) or []],
            meter_changes=[dict(m) for m in _as_list(r.get("meter_changes")) or []])

    def get_midi_notes(self, track_id: str) -> list:
        r = self._call("get_midi_notes", {"track_id": track_id})
        return [MidiNote(pitch=n["pitch"], start_beat=n["start_beat"],
                         length_beats=n["length_beats"],
                         velocity=n.get("velocity", 100),
                         channel=n.get("channel", 0),
                         audible_length_beats=n.get("audible_length_beats"),
                         region_id=n.get("region_id"),
                         may_ring_on=True if n.get("may_ring_on") else None,
                         ring_safe_length_beats=n.get("ring_safe_length_beats"))
                for n in r.get("notes", [])]

    def get_hidden_midi_notes(self, track_id: str) -> list:
        r = self._call("get_midi_notes", {"track_id": track_id,
                                          "include_hidden": True})
        if isinstance(r, dict) and r.get("error"):
            raise RuntimeError(f"ardour bridge: {r['error']}")
        hidden = r.get("hidden_notes") or []
        # an empty Lua table encodes as {}: no hidden notes
        return list(hidden) if isinstance(hidden, list) else []

    # ---- write ----
    def list_instruments(self) -> list:
        r = self._call("list_instruments")
        instruments = r.get("instruments", [])
        gm = r.get("general_midi")
        if gm == []:
            gm = {}             # an empty Lua table arrives as a JSON list
        if gm is None:
            # A bridge from before 2026-10-10 does not say what plays the gm:
            # ids. create_midi_track routes them to GMSynth, so offer them only
            # when GMSynth is installed. (This used to look for a-fluidsynth,
            # which create_midi_track never uses: on stock Debian Ardour every
            # gm: id became Reasonable Synth while the list promised 129 GM
            # instruments and a drum kit.)
            synth = next((i for i in instruments
                          if i.get("id") == "http://gareus.org/oss/lv2/gmsynth"), None)
            gm = {"programs": synth and {"id": synth["id"], "name": synth.get("name", "GMSynth")},
                  "drums": synth and {"id": synth["id"], "name": synth.get("name", "GMSynth"),
                                      "any_channel": False, "channel": 9}}
        programs, drums = gm.get("programs"), gm.get("drums")
        if programs:
            instruments.extend({
                "id": f"gm:{program}", "name": name,
                "creator": f"General MIDI / {programs.get('name', 'GMSynth')}",
                "category": "General MIDI", "type": "GM", "presets": [],
            } for program, name in enumerate(GENERAL_MIDI_PROGRAMS))
        if drums:
            entry = {
                "id": "gm:drums", "name": "Drum Kit",
                "creator": f"General MIDI / {drums.get('name', '')}",
                "category": "Drums & Percussion", "type": "GM",
                "presets": [], "drum_kit": True,
            }
            if not drums.get("any_channel"):
                entry["note"] = ("Drums play only on MIDI channel 10: give drum "
                                 "notes channel 9 (insert_drum_pattern does).")
            instruments.append(entry)
        return instruments

    def create_midi_track(self, name: str, instrument_id: Optional[str] = None,
                          preset: Optional[str] = None):
        args = {"name": name}
        if instrument_id:
            args["instrument_id"] = instrument_id
        if preset:
            args["preset"] = preset
        r = self._mutate("create_midi_track", args)
        # What Ardour actually loaded, which can differ from what was asked
        # for (no GM synth installed, no drum kit). The tool reports it.
        self.last_created_track = {
            k: r.get(k) for k in ("instrument_id", "instrument_name", "drum_kit",
                                  "drum_channel", "gm_program", "starting_gain_db",
                                  "note")
            if r.get(k) not in (None, "")}
        return r["track_id"], self._record_action(r)

    def insert_midi_notes(self, track_id: str, notes: list,
                          start_beat: float = 0.0) -> str:
        payload = [{"pitch": n.pitch, "start_beat": n.start_beat + start_beat,
                    "length_beats": n.length_beats, "velocity": n.velocity,
                    "channel": n.channel} for n in notes]
        r = self._mutate("insert_midi_notes",
                         {"track_id": track_id, "notes": payload})
        # A note landing on the same pitch, channel and tick as one already
        # there replaces it instead of doubling it (see the Lua handler).
        self.last_insert = {
            "replaced_same_onset": int(r.get("replaced_same_onset") or 0),
            "duplicates_in_call": int(r.get("duplicates_in_call") or 0),
            "replaced_near_onset": int(r.get("replaced_near_onset") or 0),
            "tails_trimmed": int(r.get("tails_trimmed") or 0),
            **_hidden_source_fields(r)}
        return self._record_action(r)

    def replace_midi_notes(self, track_id: str, notes: list,
                           start_beat: float = 0.0,
                           end_beat: Optional[float] = None) -> str:
        # Positions go over the wire as given: absolute, same frame as
        # get_midi_notes. end_beat None is sent as an absent key, which the
        # Lua side reads as nil ("to the end").
        payload = []
        for n in notes:
            if isinstance(n, dict):
                payload.append({"pitch": n["pitch"], "start_beat": n["start_beat"],
                                "length_beats": n["length_beats"],
                                "velocity": n.get("velocity", 100),
                                "channel": n.get("channel", 0)})
            else:
                payload.append({"pitch": n.pitch, "start_beat": n.start_beat,
                                "length_beats": n.length_beats,
                                "velocity": n.velocity, "channel": n.channel})
        args = {"track_id": track_id, "notes": payload,
                "start_beat": start_beat}
        if end_beat is not None:
            args["end_beat"] = end_beat
        r = self._mutate("replace_midi_notes", args)
        # tails nudged a hair past their region's end are trimmed there rather
        # than growing the region a bar (see the Lua handler)
        self.last_replace = {"tails_trimmed": int(r.get("tails_trimmed") or 0),
                             "replaced_same_onset": int(r.get("replaced_same_onset") or 0),
                             "replaced_near_onset": int(r.get("replaced_near_onset") or 0),
                             **_hidden_source_fields(r)}
        return self._record_action(r)

    def set_tempo(self, bpm: float) -> str:
        r = self._mutate("set_tempo", {"bpm": bpm})
        # curves kept on their beats and audio regions now off them; the tool
        # reports these (an empty Lua table encodes as {})
        self.last_set_tempo = {k: (v if isinstance(v, list) else [])
                               for k, v in (r or {}).items()
                               if k in ("automation_kept_on_beat", "audio_regions_off_beat")}
        return self._record_action(r)

    def set_meter(self, divisions: int, note_value: int) -> str:
        r = self._mutate("set_meter", {"divisions": int(divisions),
                                       "note_value": int(note_value)})
        return self._record_action(r)

    def set_track_gain(self, track_id: str, gain_db: float) -> str:
        r = self._mutate("set_track_gain",
                         {"track_id": track_id, "gain_db": gain_db})
        return self._record_action(r)

    def set_track_mute(self, track_id: str, muted: bool) -> str:
        r = self._mutate("set_track_mute",
                         {"track_id": track_id, "muted": muted})
        return self._record_action(r)

    def add_marker(self, name: str, position_seconds: Optional[float] = None,
                   position_beats: Optional[float] = None) -> str:
        args = {"name": name}
        if position_beats is not None:
            args["position_beats"] = position_beats
        else:
            args["position_seconds"] = position_seconds or 0.0
        r = self._mutate("add_marker", args)
        self.last_marker = {k: r.get(k) for k in ("position", "beat") if r.get(k) is not None}
        return self._record_action(r)

    def import_audio(self, track_id: str, file_path: str,
                     position_seconds: float = 0.0) -> str:
        # Live Ardour imports nothing and raises nothing for a missing file
        # (LIVE_ARDOUR.md); say so plainly before anything is sent. The
        # bridge checks again on its side (Ardour may see another filesystem
        # view only if HOME differs, which the mailbox already rules out).
        if not file_path or not os.path.isfile(file_path):
            raise FileNotFoundError(f"import_audio: no such audio file: {file_path!r}")
        if not os.access(file_path, os.R_OK):
            raise PermissionError(f"import_audio: cannot read {file_path!r}")
        file_path = self._audio_for_session_rate(file_path)
        result = self._mutate("import_audio", {
            "track_id": track_id, "file_path": file_path,
            "position_seconds": position_seconds})
        imported_track = result.get("track_id")
        if not imported_track:
            raise RuntimeError("Ardour did not create an audio track")
        # The bridge journaled the import the moment it succeeded, so it is
        # recorded now — even if the region check below fails, undo has to
        # line up with that journal entry.
        action_id = self._record_action(result)
        deadline = time.time() + self.rpc_timeout
        while time.time() < deadline:
            content = self._call("get_track_content",
                                 {"track_id": imported_track})
            regions = content.get("regions", [])
            if any(r.get("length_samples", 0) > 0 for r in regions):
                return action_id
            time.sleep(0.1)
        raise RuntimeError(
            f"Ardour created '{imported_track}' but its audio region is empty "
            f"(recorded as action {action_id}, so undo can remove it)")

    # ---- arrangement ----
    def get_regions(self, track_id: str) -> list:
        result = self._call("get_regions", {"track_id": track_id})
        if isinstance(result, dict) and result.get("error"):
            raise RuntimeError(f"ardour bridge: {result['error']}")
        return list(result.get("regions", []))

    @staticmethod
    def _region_args(track_id, region_index, region_id) -> dict:
        args = {"track_id": track_id}
        if region_id is not None:
            args["region_id"] = str(region_id)
        if region_index is not None:
            args["region_index"] = region_index
        return args

    def move_region(self, track_id: str, region_index: Optional[int],
                    to_beat: float, region_id: Optional[str] = None) -> dict:
        args = self._region_args(track_id, region_index, region_id)
        args["to_beat"] = to_beat
        r = self._mutate("move_region", args)
        out = dict(r)
        out["action_id"] = self._record_action(r)
        return out

    def duplicate_region(self, track_id: str, region_index: Optional[int],
                         times: int = 1, at_beat: Optional[float] = None,
                         region_id: Optional[str] = None) -> dict:
        args = self._region_args(track_id, region_index, region_id)
        args["times"] = times
        if at_beat is not None:
            args["at_beat"] = at_beat
        r = self._mutate("duplicate_region", args)
        out = dict(r)
        # an empty Lua table encodes as {}
        if not isinstance(out.get("copy_region_ids", []), list):
            out["copy_region_ids"] = []
        out["action_id"] = self._record_action(r)
        return out

    def set_region_muted(self, track_id: str, region_index: Optional[int],
                         muted: bool = True, region_id: Optional[str] = None) -> dict:
        args = self._region_args(track_id, region_index, region_id)
        args["muted"] = bool(muted)
        r = self._mutate("set_region_muted", args)
        out = dict(r)
        out["action_id"] = self._record_action(r)
        return out

    def remove_region(self, track_id: str, region_index: Optional[int],
                      region_id: Optional[str] = None) -> dict:
        r = self._mutate("remove_region", self._region_args(track_id, region_index, region_id))
        out = dict(r)
        out["action_id"] = self._record_action(r)
        return out

    def split_region(self, track_id: str, region_index: Optional[int],
                     at_beat: float, region_id: Optional[str] = None) -> dict:
        args = self._region_args(track_id, region_index, region_id)
        args["at_beat"] = at_beat
        r = self._mutate("split_region", args)
        out = dict(r)
        if not isinstance(out.get("new_region_ids", []), list):
            out["new_region_ids"] = []
        out["action_id"] = self._record_action(r)
        return out

    # ---- automation ----
    def get_automation(self, track_id: str) -> dict:
        result = self._call("get_automation", {"track_id": track_id})
        if isinstance(result, dict) and result.get("error"):
            raise RuntimeError(f"ardour bridge: {result['error']}")
        return dict(result)

    def write_automation(self, track_id: str, parameter: str, points: list,
                         clear: str = "range", play: bool = True,
                         plugin=None, plugin_parameter=None, bus_id=None) -> dict:
        # validated here too, so a bad request never reaches Ardour and never
        # takes an action id
        pts = check_automation_points(parameter, points, clear)
        args = {"track_id": track_id, "parameter": parameter,
                "points": [{"beat": b, "value": v} for b, v in pts],
                "clear": clear, "play": bool(play)}
        if parameter == "plugin":
            args["plugin"] = plugin
            args["plugin_parameter"] = plugin_parameter
        if parameter == "send":
            if not bus_id:
                raise ValueError("a send curve needs bus_id (the bus the send goes to)")
            args["bus_id"] = bus_id
        r = self._mutate("write_automation", args)
        out = dict(r)
        out["action_id"] = self._record_action(r)
        return out

    # ---- effect plugins ----
    def create_bus(self, name: str, tracks: Optional[list] = None) -> dict:
        r = self._mutate("create_bus", {"name": name, "tracks": list(tracks or [])})
        out = dict(r)
        out["action_id"] = self._record_action(r)
        out["tracks"] = _as_list(out.get("tracks")) or []
        out["feeds"] = _as_list(out.get("feeds")) or []
        return out

    def route_to_bus(self, tracks: list, bus_id: str) -> dict:
        r = self._mutate("route_to_bus", {"tracks": list(tracks), "bus_id": bus_id})
        out = dict(r)
        out["action_id"] = self._record_action(r)
        out["tracks"] = _as_list(out.get("tracks")) or []
        return out

    def add_vocoder(self, track_id: str, modulator_id: str,
                    plugin_id: Optional[str] = None) -> dict:
        args = {"track_id": track_id, "modulator_id": modulator_id}
        if plugin_id:
            args["plugin_id"] = plugin_id
        r = self._mutate("add_vocoder", args)
        out = dict(r)
        # a carrier already wired to this modulator changes nothing: no undo
        # step is recorded (one would undo the action before it)
        out["action_id"] = None if r.get("already_wired") else self._record_action(r)
        out["repaired"] = _as_list(out.get("repaired")) or []
        for k in ("modulator_pins", "modulator_feeds", "modulator_fed_before"):
            out[k] = _as_list(out.get(k)) or []
        return out

    def add_send(self, tracks: list, bus_id: str, level_db: float,
                 pre_fader: Optional[bool] = None) -> dict:
        args = {"tracks": list(tracks), "bus_id": bus_id, "level_db": float(level_db)}
        if pre_fader is not None:
            args["pre_fader"] = bool(pre_fader)
        r = self._mutate("add_send", args)
        out = dict(r)
        out["action_id"] = self._record_action(r)
        out["sends"] = _sends(out.get("sends"))
        out["sent_from"] = _sends(out.get("sent_from"))
        return out

    def remove_send(self, tracks: list, bus_id: str) -> dict:
        r = self._mutate("remove_send", {"tracks": list(tracks), "bus_id": bus_id})
        out = dict(r)
        out["action_id"] = self._record_action(r)
        out["tracks"] = _as_list(out.get("tracks")) or []
        return out

    def get_buses(self) -> list:
        r = self._call("get_buses", {})
        return [_bus(b) for b in _as_list(r.get("buses")) or []]

    def list_effects(self) -> list:
        r = self._call("list_effects", {})
        return list(r.get("effects") or [])

    def add_effect(self, track_id: str, effect_id: str,
                   preset: Optional[str] = None) -> dict:
        args = {"track_id": track_id, "effect_id": effect_id}
        if preset:
            args["preset"] = preset
        r = self._mutate("add_effect", args)
        out = dict(r)
        out["action_id"] = self._record_action(r)
        return out

    def get_plugins(self, track_id: str, plugin=None,
                    parameters: bool = False) -> dict:
        args = {"track_id": track_id, "parameters": bool(parameters)}
        if plugin is not None:
            args["plugin"] = plugin
        r = self._call("get_plugins", args)
        if isinstance(r, dict) and r.get("error"):
            raise RuntimeError(f"ardour bridge: {r['error']}")
        out = dict(r)
        if out.get("plugins") == {}:
            out["plugins"] = []
        return out

    def set_instrument_preset(self, track_id: str, preset: str,
                              plugin=None) -> dict:
        args = {"track_id": track_id, "preset": preset}
        if plugin is not None:
            args["plugin"] = plugin
        r = self._mutate("set_instrument_preset", args)
        out = dict(r)
        out["action_id"] = self._record_action(r)
        return out

    def set_plugin_parameter(self, track_id: str, plugin, parameter: str,
                             value: float) -> dict:
        r = self._mutate("set_plugin_parameter", {
            "track_id": track_id, "plugin": plugin, "parameter": parameter,
            "value": float(value)})
        out = dict(r)
        out["action_id"] = self._record_action(r)
        return out

    def _target_sample_rate(self) -> Optional[int]:
        try:
            rate = int(self._call("get_session_overview").get("sample_rate", 0))
            return rate if rate > 0 else None
        except Exception:
            return None

    def _audio_sample_rate(self, file_path: str) -> Optional[int]:
        try:
            p = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "a:0",
                 "-show_entries", "stream=sample_rate", "-of",
                 "default=noprint_wrappers=1:nokey=1", file_path],
                check=True, capture_output=True, text=True, timeout=30)
            return int(p.stdout.strip())
        except Exception:
            return None

    def _resample_audio(self, file_path: str, sample_rate: int) -> str:
        src = Path(file_path)
        out_dir = STEM_DIR / "generated"
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"{src.stem}_{sample_rate}hz_{uuid.uuid4().hex[:8]}.wav"
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src),
             "-ar", str(sample_rate), "-c:a", "pcm_s24le", str(out)],
            check=True, timeout=180)
        if not out.exists() or out.stat().st_size < 1000:
            raise RuntimeError("resampled audio file was not created")
        return str(out)

    def _audio_for_session_rate(self, file_path: str) -> str:
        target = self._target_sample_rate()
        source = self._audio_sample_rate(file_path)
        if not target or not source or target == source:
            return file_path
        return self._resample_audio(file_path, target)

    # ---- ears: render the session through Ardour's own export ----
    def render_audio(self, start_beat: float, end_beat: float, folder: str,
                     name: str = "stem_render", solo: Optional[list] = None,
                     timeout: float = 600.0) -> dict:
        """Render beats start..end of the live session to <folder>/<name>.wav
        with Ardour's export (master bus, real level, 32-bit float), only
        the `solo` tracks audible when given. Undo-neutral. Export runs at
        Ardour's freewheel speed, so the RPC waits up to `timeout` seconds."""
        args = {"start_beat": float(start_beat), "end_beat": float(end_beat),
                "folder": str(folder), "name": name}
        if solo:
            args["solo"] = list(solo)
        saved = self.rpc_timeout
        self.rpc_timeout = max(saved, timeout)
        try:
            r = self._call("render_audio", args)
        finally:
            self.rpc_timeout = saved
        if isinstance(r, dict) and (r.get("error") or r.get("ok") is False):
            raise RuntimeError(f"ardour bridge: {r.get('error') or 'render refused'}")
        return r

    # ---- transport ----
    def transport_play(self, from_start: bool = True) -> None:
        # from_start=False rolls from where the playhead is (after locate)
        self._call("transport_play", {} if from_start else {"from_start": False})

    def transport_stop(self) -> None:
        self._call("transport_stop")

    def locate(self, seconds: float) -> None:
        self._call("locate", {"seconds": seconds})

    # ---- undo ----
    def _undo_top(self) -> bool:
        """Ask the bridge to undo its top journal entry, naming it when the
        bridge gave us its id. False if the bridge refused or had nothing."""
        top = self._action_seq[-1]
        args = ({"action_id": top}
                if top in getattr(self, "_bridge_ids", set()) else {})
        self.last_undo_error = None
        try:
            r = self._call("undo", args)
        except RuntimeError as e:
            self.last_undo_error = str(e).replace("ardour bridge: ", "")
            return False
        if isinstance(r, dict) and r.get("unknown") and top in getattr(self, "_bridge_ids", set()):
            # an id from an earlier Ardour run (or one the bridge no longer
            # holds): drop what the bridge does not have, say why
            self._forget_ids_not_on_bridge()
            self.last_undo_error = self.RESTART_NOTE
            return False
        if isinstance(r, dict) and (r.get("error") or r.get("ok") is False):
            self.last_undo_error = r.get("error") or "the bridge refused the undo"
            if r.get("dropped"):
                # The bridge took the entry off its journal while refusing
                # (the user had changed that object since). Drop our id too,
                # or every later undo names an id the bridge no longer has
                # on top and is refused forever.
                self._action_seq.pop()
                getattr(self, "_bridge_ids", set()).discard(top)
            return False
        self._action_seq.pop()
        getattr(self, "_bridge_ids", set()).discard(top)
        return True

    def undo(self, action_id: Optional[str] = None) -> bool:
        self.last_undo_error = None
        if action_id is None:
            if not self._action_seq:
                return False
            return self._undo_top()
        if action_id not in self._action_seq:
            if action_id in getattr(self, "_dead_ids", set()):
                self.last_undo_error = self.RESTART_NOTE
            return False
        # undo everything back to and including action_id, newest first;
        # stop at the first refusal so our record matches what really undid
        while action_id in self._action_seq:
            if not self._undo_top():
                return False
        return True

    def save_session(self, snapshot: Optional[str] = None,
                     overwrite: bool = False) -> dict:
        """Save the session (or a named snapshot of it, without switching to
        it). Undo-neutral: nothing is journalled and _action_seq is untouched.
        A refusal comes back as a ValueError carrying the bridge's words."""
        args = {"overwrite": bool(overwrite)}
        if snapshot:
            args["snapshot"] = snapshot
        r = dict(self._call("save_session", args) or {})
        if r.get("ok") is False or r.get("saved") is False:
            raise ValueError(r.get("error") or "Ardour did not save the session")
        return r

    # ---- audio health ----
    def diagnose_audio(self, track_id: Optional[str] = None) -> dict:
        args = {"track_id": track_id} if track_id else {}
        return self._call("diagnose_audio", args)

    def add_instrument(self, track_id: str) -> dict:
        # journal=true asks the bridge to journal the plugin change so Stem's
        # undo can reverse it. Recorded only if the bridge says it did — an
        # older bridge_impl.lua ignores the flag and journals nothing, and
        # recording an action for it would knock undo out of line.
        r = self._mutate("add_instrument",
                         {"track_id": track_id, "journal": True})
        r = dict(r or {})
        if r.get("action_id"):
            r["action_id"] = self._record_action(r)
        return r

    def fix_silent_instruments(self) -> dict:
        # journaled like add_instrument (2026-10-26): before, the bridge was
        # never asked to journal it, so make_tracks_audible could not be undone
        # although bridge_impl.lua has carried the inverse all along
        r = dict(self._mutate("fix_silent_instruments", {"journal": True}) or {})
        if r.get("action_id"):
            r["action_id"] = self._record_action(r)
        return r
