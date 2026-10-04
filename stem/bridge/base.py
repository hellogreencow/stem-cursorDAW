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


@dataclass
class TrackInfo:
    track_id: str
    name: str
    kind: str           # "midi" | "audio"
    muted: bool = False
    soloed: bool = False
    gain_db: float = 0.0
    pan: float = 0.0
    plugins: list = field(default_factory=list)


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


class Bridge(ABC):
    """All mutations MUST be reversible: every mutating method returns an
    action_id that undo(action_id) can revert. No silent mutations."""

    @abstractmethod
    def connected(self) -> bool: ...

    # ---- read ----
    @abstractmethod
    def get_session_overview(self) -> SessionOverview: ...

    @abstractmethod
    def get_midi_notes(self, track_id: str) -> list: ...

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

    @abstractmethod
    def set_track_gain(self, track_id: str, gain_db: float) -> str: ...

    @abstractmethod
    def set_track_mute(self, track_id: str, muted: bool) -> str: ...

    @abstractmethod
    def add_marker(self, name: str, position_seconds: float) -> str: ...

    @abstractmethod
    def import_audio(self, track_id: str, file_path: str,
                     position_seconds: float = 0.0) -> str: ...

    # ---- transport ----
    @abstractmethod
    def transport_play(self) -> None: ...

    @abstractmethod
    def transport_stop(self) -> None: ...

    @abstractmethod
    def locate(self, seconds: float) -> None: ...

    # ---- undo ----
    @abstractmethod
    def undo(self, action_id: Optional[str] = None) -> bool:
        """Revert a specific action (or the last one if None)."""

    @abstractmethod
    def save_session(self) -> None: ...

    # ---- arrangement (concrete defaults; bridges that can, override) ----
    def get_regions(self, track_id: str) -> list:
        """The track's regions in timeline order. Each is a dict: index (0 =
        earliest; what move_region / duplicate_region take), kind ("midi" |
        "audio"), position_beat, length_beats, end_beat, midi_notes. Beats
        are session-absolute, the same frame as get_midi_notes."""
        raise NotImplementedError("this bridge cannot list regions")

    def move_region(self, track_id: str, region_index: int,
                    to_beat: float) -> dict:
        """Move one region (and so its notes) to start at to_beat. Returns a
        dict carrying action_id, from_beat and to_beat."""
        raise NotImplementedError("this bridge cannot move regions")

    def duplicate_region(self, track_id: str, region_index: int,
                         times: int = 1, at_beat: Optional[float] = None,
                         linked: bool = False) -> dict:
        """Copy one region ``times`` times, end to end, starting at at_beat
        (default: right where the region ends). MIDI copies are independent
        unless linked=True (then they share notes, like Ardour's Duplicate).
        Returns a dict carrying action_id, copies and copy_start_beats. ONE
        undoable action whatever ``times`` is."""
        raise NotImplementedError("this bridge cannot duplicate regions")

    # ---- audio health (concrete defaults; live bridge overrides) ----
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
