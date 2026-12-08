"""Bridge protocol: everything the agent can do to a DAW session.

Implementations: MockBridge (in-memory, for tests/dev) and ArdourBridge
(OSC + Lua command server against a live Ardour instance). Tools depend
only on this interface, so swapping bridges requires zero tool changes.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class MidiNote:
    pitch: int          # MIDI note number 0-127
    start_beat: float   # position in beats from region start
    length_beats: float
    velocity: int = 100
    channel: int = 0
    # Set only when a region stacked above cuts the note short in playback
    # (Ardour sends the note-off where an opaque region above it starts).
    # length_beats stays the stored length, so writing the note back as read
    # leaves it unchanged.
    audible_length_beats: Optional[float] = None
    # Which region the note sits in (the id list_regions reports; stable
    # through moves and copies). Not part of the note's value: two notes
    # that differ only in region_id are the same note.
    region_id: Optional[str] = field(default=None, compare=False)
    # Ardour 9.8 only: the note is cut where a region above starts, and 9.8
    # can drop that note-off so it rings on (bridge_impl.lua, ardour_98).
    # ring_safe_length_beats ends it one tick before the cut, which sounds
    # the same and plays right on 9.8. Not part of the note's value.
    may_ring_on: Optional[bool] = field(default=None, compare=False)
    ring_safe_length_beats: Optional[float] = field(default=None, compare=False)


@dataclass
class TrackInfo:
    track_id: str
    name: str
    kind: str           # "midi" | "audio"
    muted: bool = False
    soloed: bool = False
    gain_db: float = 0.0
    pan: Optional[float] = 0.0   # -1..1; None = the track has no panner
    plugins: list = field(default_factory=list)
    # what the track's output feeds, by route name (["Master"], ["Music"]);
    # None when the bridge does not report routing
    output: Optional[list] = None
    # aux sends: [{bus_id, level_db (None = -inf), placement "pre"|"post",
    # active}]; None when the bridge does not report sends
    sends: Optional[list] = None


@dataclass
class SessionOverview:
    name: str
    tempo: float
    meter: str
    sample_rate: int
    tracks: list            # list[TrackInfo]
    markers: list
    playhead_seconds: float
    snapshot_id: Optional[str] = None
    # buses: [{bus_id, name, gain_db, muted, plugins, inputs: [track ids],
    # feeds: [route names], sends: [...], sent_from: [{track_id, level_db,
    # placement}]}]
    buses: list = field(default_factory=list)
    # meter changes after the start, made in Ardour by hand:
    # [{bar, beat, meter}]; Stem's bar math uses the first meter throughout
    meter_changes: list = field(default_factory=list)


#: lanes write_automation / get_automation know, and their value ranges
AUTOMATION_PARAMETERS = ("gain", "pan")
#: a gain point at or below this many dB is written as silence (coefficient 0)
#: and silence reads back as this value
GAIN_SILENCE_DB = -90.0
#: Ardour's fader tops out at +6 dB (gain coefficient 2.0)
GAIN_MAX_DB = 6.0
AUTOMATION_MODES = ("manual", "play", "write", "touch", "latch")


#: write_automation's third kind of lane: a parameter of a plugin on the
#: track (a filter's cutoff, a gain plugin's level), in the parameter's own
#: units. Its range is the plugin's, so the bridge checks it.
PLUGIN_PARAMETER = "plugin"

#: and a fourth: the level of the track's aux send to a bus (``bus_id``), in
#: dB like gain. An aux send's pan has no lane of its own on stock Ardour: it
#: follows the track's pan (LIVE_ARDOUR.md, 2026-10-26).
SEND_PARAMETER = "send"


def check_automation_points(parameter: str, points: list, clear: str) -> list:
    """Validate and normalise a write_automation request the same way on
    every bridge. Returns the points sorted by beat as (beat, value) floats;
    raises ValueError with a sentence a producer can act on."""
    known = AUTOMATION_PARAMETERS + (PLUGIN_PARAMETER, SEND_PARAMETER)
    if parameter not in known:
        raise ValueError(f"parameter must be one of {', '.join(known)}, got {parameter!r}")
    if clear not in ("range", "all", "none"):
        raise ValueError(f"clear must be 'range', 'all' or 'none', got {clear!r}")
    out = []
    for p in points or []:
        if isinstance(p, dict):
            beat, value = p.get("beat"), p.get("value")
        else:
            beat, value = getattr(p, "beat", None), getattr(p, "value", None)
        try:
            beat, value = float(beat), float(value)
        except (TypeError, ValueError):
            raise ValueError(f"each point needs a numeric beat and value, got {p!r}")
        if beat != beat or value != value or beat in (float("inf"), float("-inf")):
            raise ValueError(f"bad point {p!r}")
        if beat < 0:
            raise ValueError(f"point beat must be >= 0, got {beat}")
        if parameter in ("gain", SEND_PARAMETER):
            if value > GAIN_MAX_DB + 1e-9:
                raise ValueError(f"{'send level' if parameter == SEND_PARAMETER else 'gain'} "
                                 f"points top out at +{GAIN_MAX_DB:g} dB (Ardour's fader "
                                 f"maximum), got {value:g}")
            value = max(value, GAIN_SILENCE_DB)
        elif parameter == PLUGIN_PARAMETER:
            pass                      # the plugin's own range, checked by the bridge
        elif not -1.0 - 1e-9 <= value <= 1.0 + 1e-9:
            raise ValueError(f"pan points run -1 (left) to 1 (right), got {value:g}")
        out.append((beat, value))
    out.sort(key=lambda bv: bv[0])
    for a, b in zip(out, out[1:]):
        if abs(a[0] - b[0]) < 1e-6:
            raise ValueError(f"two points on beat {a[0]:g}; a lane holds one value per "
                             "instant (for a jump, put the second point a little later, "
                             "e.g. 0.01 beats)")
    if not out and clear != "all":
        raise ValueError("no points to write (to remove a curve, send no points "
                         "with clear='all')")
    return out


class Bridge(ABC):
    """All mutations MUST be reversible: every mutating method returns an
    action_id that undo(action_id) can revert. No silent mutations."""

    @abstractmethod
    def connected(self) -> bool: ...

    # ---- read ----
    @abstractmethod
    def get_session_overview(self) -> SessionOverview: ...

    @abstractmethod
    def get_midi_notes(self, track_id: str) -> list:
        """The notes the track PLAYS, session-absolute. Where regions are
        stacked, a note under an opaque region on a higher layer, or in a
        muted region, is silent in Ardour and is not returned (see
        get_hidden_midi_notes)."""

    def get_hidden_midi_notes(self, track_id: str) -> list:
        """Notes that sit in a region but do not play: buried under an opaque
        region on a higher layer, or in a muted region. Each is a dict with
        the MidiNote fields plus ``hidden_by`` (why) and ``region_beat``.
        Bridges with no layering (the in-memory mock) have none."""
        return []

    # ---- write (all return action_id) ----
    @abstractmethod
    def list_instruments(self) -> list:
        """Return the instrument plugins currently available in the DAW."""

    @abstractmethod
    def create_midi_track(self, name: str, instrument_id: Optional[str] = None,
                          preset: Optional[str] = None) -> tuple:
        """returns (track_id, action_id)"""

    @abstractmethod
    def insert_midi_notes(self, track_id: str, notes: list,
                          start_beat: float = 0.0) -> str: ...

    @abstractmethod
    def replace_midi_notes(self, track_id: str, notes: list,
                           start_beat: float = 0.0,
                           end_beat: Optional[float] = None) -> str:
        """Remove every note on the track whose start lies in
        [start_beat, end_beat) and write ``notes`` in their place, as ONE
        undoable action. end_beat None means "to the end of the track".

        ``notes`` carry absolute positions — the same beat frame
        get_midi_notes returns — not offsets from start_beat. The range only
        decides which existing notes go; a new note may land outside it (a
        quantized 3.97 becomes 4.0). This is the one primitive every note
        edit (move, delete, quantize, transpose) is built on: the protocol
        could only add notes before it existed."""

    @abstractmethod
    def set_tempo(self, bpm: float) -> str: ...

    def set_meter(self, divisions: int, note_value: int) -> str:
        """Set the session meter at its start, e.g. (3, 4) or (6, 8).
        Notes keep their beats; bar lines move. Undoable."""
        raise NotImplementedError("this bridge cannot set the meter")

    @abstractmethod
    def set_track_gain(self, track_id: str, gain_db: float) -> str: ...

    @abstractmethod
    def set_track_mute(self, track_id: str, muted: bool) -> str: ...

    @abstractmethod
    def add_marker(self, name: str, position_seconds: Optional[float] = None,
                   position_beats: Optional[float] = None) -> str: ...

    @abstractmethod
    def import_audio(self, track_id: str, file_path: str,
                     position_seconds: float = 0.0) -> str: ...

    # ---- transport ----
    @abstractmethod
    def transport_play(self, from_start: bool = True) -> None: ...

    @abstractmethod
    def transport_stop(self) -> None: ...

    @abstractmethod
    def locate(self, seconds: float) -> None: ...

    # ---- undo ----
    @abstractmethod
    def undo(self, action_id: Optional[str] = None) -> bool:
        """Revert a specific action (or the last one if None)."""

    @abstractmethod
    def save_session(self, snapshot: Optional[str] = None,
                     overwrite: bool = False) -> dict:
        """Save the session, or a named snapshot of it (kept on the current
        snapshot). Undo-neutral. Returns at least {saved, snapshot}; raises
        ValueError on a refused name or an existing snapshot without
        overwrite."""

    # ---- arrangement (concrete defaults; bridges that can, override) ----
    def get_regions(self, track_id: str) -> list:
        """The track's regions in timeline order. Each is a dict: index (0 =
        earliest), region_id (stable through moves, copies and undo; what
        move_region / duplicate_region take, or the index), kind ("midi" |
        "audio"), position_beat, length_beats, end_beat, midi_notes. Beats
        are session-absolute, the same frame as get_midi_notes."""
        raise NotImplementedError("this bridge cannot list regions")

    def move_region(self, track_id: str, region_index: Optional[int],
                    to_beat: float, region_id: Optional[str] = None) -> dict:
        """Move one region (and so its notes) to start at to_beat. The region
        is named by region_id (stable; wins when both are given) or by
        region_index. Returns a dict carrying action_id, region_id,
        from_beat and to_beat."""
        raise NotImplementedError("this bridge cannot move regions")

    def duplicate_region(self, track_id: str, region_index: Optional[int],
                         times: int = 1, at_beat: Optional[float] = None,
                         region_id: Optional[str] = None) -> dict:
        """Copy one region ``times`` times, end to end, starting at at_beat
        (default: right where the region ends). MIDI copies are independent:
        editing one copy's notes leaves the others alone. Returns a dict
        carrying action_id, copies, copy_start_beats and copy_region_ids
        (the copies' ids, in timeline order). ONE undoable action whatever
        ``times`` is."""
        raise NotImplementedError("this bridge cannot duplicate regions")

    def set_region_muted(self, track_id: str, region_index: Optional[int],
                         muted: bool = True, region_id: Optional[str] = None) -> dict:
        """Mute (or unmute) one region: it stays where it is, with its notes,
        and plays nothing. Returns a dict carrying action_id, region_id,
        muted, changed, from_beat and to_beat (the span it covers)."""
        raise NotImplementedError("this bridge cannot mute a single region")

    def remove_region(self, track_id: str, region_index: Optional[int],
                      region_id: Optional[str] = None) -> dict:
        """Take one region (and its notes) off the track. Undo puts the same
        region back with the same id. Returns a dict carrying action_id,
        region_id, from_beat, to_beat and notes_removed."""
        raise NotImplementedError("this bridge cannot remove a single region")

    def split_region(self, track_id: str, region_index: Optional[int],
                     at_beat: float, region_id: Optional[str] = None) -> dict:
        """Split one region in two at a session beat strictly inside it.
        Returns a dict carrying action_id, new_region_ids (timeline order)
        and pieces ([{region_id, from_beat, to_beat}] x2)."""
        raise NotImplementedError("this bridge cannot split regions")

    # ---- automation (concrete defaults; bridges that can, override) ----
    def get_automation(self, track_id: str) -> dict:
        """The track's fader and pan automation lanes, in one read::

            {"track_id": ..., "gain": {"mode", "unit", "points"},
                              "pan":  {"mode", "unit", "points"}}

        mode is Ardour's automation state for the lane: "manual" (Ardour
        calls it Off), "play", "write", "touch" or "latch". points are
        ``{"beat", "value"}`` in timeline order, beats session-absolute.
        Gain values are dB, with GAIN_SILENCE_DB standing for silence; pan
        values run -1 (hard left) to +1 (hard right)."""
        raise NotImplementedError("this bridge cannot read automation")

    def write_automation(self, track_id: str, parameter: str, points: list,
                         clear: str = "range", play: bool = True,
                         plugin=None, plugin_parameter=None, bus_id=None) -> dict:
        """Write a curve on the track's gain or pan lane, or (parameter
        "plugin") on one parameter of a plugin on the track: ``plugin`` is
        its index in the track's plugin list or its name, ``plugin_parameter``
        the parameter's name; values are in the parameter's own units; or
        (parameter "send") on the level of the track's aux send to ``bus_id``,
        in dB. get_automation reads send lanes back as "send <bus>".

        points: ``{"beat", "value"}`` dicts (units as in get_automation).
        clear: "range" removes the lane's existing points between the first
        and last new beat first (default: the new curve replaces that
        stretch), "all" empties the whole lane first, "none" adds on top.
        points may be empty only with clear="all" (that removes the curve).
        play: set the lane to Play so the curve is heard (an emptied lane is
        set back to Manual instead, so the fader works again).

        ONE undoable action, which restores the lane's points and its mode.
        Returns a dict carrying action_id, points_written, points_removed,
        mode and previous_mode."""
        raise NotImplementedError("this bridge cannot write automation")

    # ---- effect plugins (concrete defaults; bridges that can, override) ----
    def list_effects(self) -> list:
        """Installed effect plugins (not instruments): dicts with id, name,
        creator, category, type and presets (a count)."""
        raise NotImplementedError("this bridge cannot list effect plugins")

    def add_effect(self, track_id: str, effect_id: str,
                   preset: Optional[str] = None) -> dict:
        """Insert an effect after the track's other plugins, before its
        fader. ONE undoable action. Returns action_id and plugin: {index,
        name, id, parameters: [{name, min, max, default, value, ...}]}."""
        raise NotImplementedError("this bridge cannot add effect plugins")

    def get_plugins(self, track_id: str, plugin=None,
                    parameters: bool = False) -> dict:
        """The track's plugin chain ({"plugins": [{index, name, id,
        instrument, parameters?}]}); one plugin with its parameters when
        ``plugin`` (index or name) is given."""
        raise NotImplementedError("this bridge cannot read plugins")

    def set_instrument_preset(self, track_id: str, preset: str,
                              plugin=None) -> dict:
        """Load another preset on the track's instrument (or the plugin
        named, by index or name), live. ONE undoable action when a preset
        was loaded before (undo loads it again). Returns action_id, plugin,
        plugin_index, preset (the label loaded), previous and undoable."""
        raise NotImplementedError("this bridge cannot swap instrument presets")

    def set_plugin_parameter(self, track_id: str, plugin, parameter: str,
                             value: float) -> dict:
        """Set one plugin parameter (its own units). ONE undoable action.
        Refused while an automation curve plays on that parameter."""
        raise NotImplementedError("this bridge cannot set plugin parameters")

    # ---- buses (concrete defaults; bridges that can, override) ----
    def create_bus(self, name: str, tracks: Optional[list] = None) -> dict:
        """Create a stereo audio bus feeding the Master and route the given
        tracks' outputs into it (instead of the Master). ONE undoable action:
        undo routes the tracks back where they went and removes the bus.
        Returns action_id, bus_id, tracks and feeds."""
        raise NotImplementedError("this bridge cannot create buses")

    def route_to_bus(self, tracks: list, bus_id: str) -> dict:
        """Route tracks (or buses) into a bus, or back to "Master". ONE
        undoable action restoring the previous connections."""
        raise NotImplementedError("this bridge cannot route tracks")

    def add_vocoder(self, track_id: str, modulator_id: str,
                    plugin_id: Optional[str] = None) -> dict:
        """Insert a vocoder (Calf Vocoder) after the carrier track's
        plugins, give it a side-chain input and move the modulator track's
        outputs onto it (the bare modulator is then heard only through the
        vocoder). ONE undoable action: undo removes the vocoder and puts the
        modulator's outputs back. Returns action_id, plugin, sidechain_port,
        modulator_pins, modulator_feeds and modulator_fed_before."""
        raise NotImplementedError("this bridge cannot add a vocoder")

    def add_send(self, tracks: list, bus_id: str, level_db: float,
                 pre_fader: Optional[bool] = None) -> dict:
        """Give each track (or bus) an aux send to bus_id at level_db, or
        set the level of the send it already has (Ardour keeps one send per
        target). A new send is post-fader unless pre_fader; an existing
        send keeps its place (None = no preference). ONE undoable action: undo
        removes the new sends and puts changed levels back. Returns
        action_id, bus_id, sends [{track_id, level_db, placement, added,
        previous_level_db?}] and sent_from (every send into the bus)."""
        raise NotImplementedError("this bridge cannot add sends")

    def remove_send(self, tracks: list, bus_id: str) -> dict:
        """Remove the tracks' sends to bus_id. ONE undoable action: undo
        puts each send back at its level and place."""
        raise NotImplementedError("this bridge cannot remove sends")

    def get_buses(self) -> list:
        """[{bus_id, name, gain_db, muted, plugins, inputs, feeds, sends,
        sent_from}]"""
        return []

    # ---- audio health (concrete defaults; live bridge overrides) ----
    def render_audio(self, start_beat: float, end_beat: float, folder: str,
                     name: str = "stem_render", solo: Optional[list] = None,
                     timeout: float = 600.0) -> dict:
        """Render a beat range of the session (master, or only `solo` tracks)
        to <folder>/<name>.wav. Returns {"file", "sample_rate", ...}.
        Undo-neutral (Stem's ears: stem/ears)."""
        raise NotImplementedError("this bridge cannot render audio")

    def diagnose_audio(self, track_id: Optional[str] = None) -> dict:
        """Report why playback might be silent: engine, master routing,
        per-track instrument state. Bridges without a live engine return a
        no-op marker."""
        return {"supported": False,
                "note": "audio diagnostics need a live Ardour session"}

    def add_instrument(self, track_id: str) -> dict:
        """Give one MIDI track an audible instrument: add the built-in synth
        if it has none, or replace a silent a-fluidsynth. Not a free plugin
        loader — the bridge picks the synth. The result carries an action_id
        only when the bridge journaled the change so Stem's undo can reverse
        it; Ardour's own undo keeps no record of plugin changes."""
        return {"ok": False, "note": "not supported by this bridge"}

    def fix_silent_instruments(self) -> dict:
        """Make silent MIDI tracks audible (add/replace a working synth).
        Returns the list of tracks changed."""
        return {"ok": False, "fixed": [], "count": 0,
                "note": "not supported by this bridge"}
