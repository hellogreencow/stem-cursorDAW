"""Core tools: session read/write, MIDI, theory-backed music intelligence.

The model picks intent (key, style, mood); deterministic theory code picks
the actual pitches. The LLM never free-hands raw note numbers for harmonic
material unless explicitly placing user-specified notes.
"""
from typing import List, Optional
from pydantic import BaseModel, Field

from .registry import ToolRegistry
from .verification import (RINGING_WARNING, diff, fingerprint, journal_for,
                           verification_enabled)
from ..bridge.base import MidiNote
from ..theory import (
    Scale, ScaleType, Chord, ChordType, ChordProgression,
    DrumPattern, PatternLibrary,
)
from ..theory import analysis

registry = ToolRegistry()

NOTE_NAMES = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']
FLAT_EQUIV = {'DB': 'C#', 'EB': 'D#', 'GB': 'F#', 'AB': 'G#', 'BB': 'A#'}


def _root_index(root: str) -> int:
    r = root.strip().upper().replace('♯', '#').replace('♭', 'B')
    r = FLAT_EQUIV.get(r, r)
    if r not in NOTE_NAMES:
        raise ValueError(f"unknown root note: {root}")
    return NOTE_NAMES.index(r)


# ============ READ ============

class Empty(BaseModel):
    pass


def _instrument_of(track) -> Optional[str]:
    """Name of the instrument a track plays, from its plugin chain.

    The Ardour bridge flags each plugin (``instrument: true/false``); the
    in-memory mock lists bare ``{"id": ...}`` entries for a MIDI track's
    synth, so there the first plugin of a MIDI track is taken."""
    plugins = [p for p in (track.plugins or []) if isinstance(p, dict)]
    flagged = [p for p in plugins if "instrument" in p]
    if flagged:
        for p in flagged:
            if p.get("instrument"):
                return p.get("name") or p.get("id")
        return None
    if track.kind == "midi" and plugins:
        return plugins[0].get("name") or plugins[0].get("id")
    return None


@registry.register("get_session_overview",
                   "Read the current DAW session: tempo, meter, tracks (with "
                   "the instrument each plays, pan, mute and solo), markers, "
                   "playhead.",
                   Empty)
def get_session_overview(args, ctx):
    s = ctx.bridge.get_session_overview()
    return {
        "name": s.name, "tempo": s.tempo, "meter": s.meter,
        # quarter-note beats per bar: bar N starts at beat (N-1) * this
        "beats_per_bar": _parse_meter(s.meter)[0],
        "playhead_seconds": s.playhead_seconds,
        "tracks": [{"track_id": t.track_id, "name": t.name, "kind": t.kind,
                    "instrument": _instrument_of(t),
                    "muted": t.muted, "soloed": t.soloed,
                    "gain_db": t.gain_db, "pan": t.pan}
                   for t in s.tracks],
        "markers": s.markers,
    }


class TrackRef(BaseModel):
    track_id: str = Field(description="Track id from get_session_overview")


class NotesQuery(BaseModel):
    track_id: str = Field(description="Track id from get_session_overview")
    include_hidden: bool = Field(
        default=False,
        description="Also list notes that are in a region but do not play "
                    "(buried under a region on a higher layer, or in a muted "
                    "region), with why")
    region_id: Optional[str] = Field(
        default=None,
        description="Only the notes in this region (region_id from "
                    "list_regions or duplicate_region), e.g. to read one copy "
                    "of a loop before adding a fill to it")


def _note_out(n):
    out = {"pitch": n.pitch, "start_beat": n.start_beat,
           "length_beats": n.length_beats, "velocity": n.velocity}
    if getattr(n, "audible_length_beats", None) is not None:
        out["audible_length_beats"] = n.audible_length_beats
    if getattr(n, "may_ring_on", None):
        out["may_ring_on"] = True
        if getattr(n, "ring_safe_length_beats", None) is not None:
            out["ring_safe_length_beats"] = n.ring_safe_length_beats
    return out




@registry.register(
    "get_midi_notes",
    "Read the MIDI notes a track plays. Where regions are stacked, Ardour "
    "plays the top one: notes buried under it (or in a muted region) are "
    "silent and left out; 'hidden' counts them, include_hidden lists them. "
    "audible_length_beats: a region above cuts this note short. region_id "
    "limits the read to one region (one copy of a loop). may_ring_on (Ardour "
    "9.8 only): that cut may fail and the note ring on; see ringing_warning.",
    NotesQuery)
def get_midi_notes(args, ctx):
    notes = ctx.bridge.get_midi_notes(args.track_id)
    hidden = ctx.bridge.get_hidden_midi_notes(args.track_id)
    if args.region_id is not None:
        rid = str(args.region_id).strip()
        try:
            regions = ctx.bridge.get_regions(args.track_id)
        except NotImplementedError:
            return {"error": "this bridge cannot name regions; read without region_id"}
        match = [g for g in regions if str(g.get("region_id")) == rid]
        if not match:
            return {"error": f"no region with id {rid} on that track (it was removed "
                             "or undone, or it is on another track); call list_regions"}
        if any(getattr(n, "region_id", None) is None for n in notes):
            return {"error": "this bridge does not say which region a note is in; "
                             "read without region_id"}
        g = match[0]
        notes = [n for n in notes if n.region_id == rid]
        hidden = [h for h in hidden if str(h.get("region_id")) == rid]
        out = {"region": {k: g.get(k) for k in ("region_id", "index", "position_beat",
                                                 "end_beat") if g.get(k) is not None},
               "notes": [_note_out(n) for n in notes]}
    else:
        out = {"notes": [_note_out(n) for n in notes]}
    ringing = sum(1 for n in notes if getattr(n, "may_ring_on", None))
    if ringing:
        out["ringing"] = ringing
        out["ringing_warning"] = RINGING_WARNING.format(n=ringing)
    if hidden:
        out["hidden"] = len(hidden)
        if args.include_hidden:
            out["hidden_notes"] = [
                {k: h.get(k) for k in ("pitch", "start_beat", "length_beats",
                                       "velocity", "hidden_by", "region_beat",
                                       "region_id")
                 if h.get(k) is not None}
                for h in hidden]
        else:
            out["hidden_note"] = (f"{len(hidden)} note(s) on this track are in a region "
                                  "but do not play (buried under a region on a higher "
                                  "layer, or muted); edits leave them alone")
    return out


class MixerQuery(BaseModel):
    track_id: Optional[str] = Field(
        default=None, description="Limit to one track; omit for the whole mixer")


@registry.register(
    "get_mixer_state",
    "Read the mixer: level (gain in dB), pan (-1 left .. 1 right; null when "
    "the track has no panner), mute and solo state, the instrument, and the "
    "plugin chain of every track. Use before any mix move so you know where "
    "the faders actually are instead of guessing.",
    MixerQuery)
def get_mixer_state(args, ctx):
    overview = ctx.bridge.get_session_overview()
    tracks = overview.tracks
    if args.track_id:
        tracks = [t for t in tracks if t.track_id == args.track_id]
        if not tracks:
            return {"error": f"no such track: {args.track_id}"}
    strips = [{
        "track_id": t.track_id,
        "name": t.name,
        "kind": t.kind,
        "gain_db": t.gain_db,
        "pan": t.pan,
        "muted": t.muted,
        "soloed": t.soloed,
        "instrument": _instrument_of(t),
        "plugins": list(t.plugins or []),
    } for t in tracks]
    return {
        "tracks": strips,
        "count": len(strips),
        "tempo": overview.tempo,
        "meter": overview.meter,
        # Honesty about the bridge's limits: the Bridge protocol carries no
        # sends/routing yet, so this tool reports what exists rather than
        # inventing a routing graph. PLAN.md lists both; see TOOLBOX_AUDIT.md.
        "not_reported": ["sends", "routing", "input/output connections",
                         "meter levels (live signal)"],
    }


@registry.register(
    "get_playhead",
    "Where the playhead is right now, in seconds AND in bars/beats. Use this "
    "when the user says 'here', 'at the playhead' or 'from where I am' so "
    "notes land where they are looking.",
    Empty)
def get_playhead(args, ctx):
    overview = ctx.bridge.get_session_overview()
    seconds = overview.playhead_seconds or 0.0
    tempo = overview.tempo or 120.0
    beats = seconds * tempo / 60.0
    beats_per_bar, note_value, meter_note = _parse_meter(overview.meter)
    bar = int(beats // beats_per_bar) + 1
    beat_in_bar = beats - (bar - 1) * beats_per_bar + 1
    return {
        "playhead_seconds": round(seconds, 6),
        "playhead_beats": round(beats, 6),
        "bar": bar,
        "beat_in_bar": round(beat_in_bar, 6),
        "tempo": tempo,
        "meter": overview.meter,
        "beats_per_bar": beats_per_bar,
        "note": meter_note,
    }


def _bar_beats(ctx) -> float:
    """Quarter-note beats in one bar of the session meter (4 in 4/4, 3 in 3/4
    and 6/8). The default length of 'a chord' and 'a bar' in the write tools."""
    try:
        return _parse_meter(ctx.bridge.get_session_overview().meter)[0]
    except Exception:
        return 4.0


def _parse_meter(meter: str):
    """'4/4' -> (4.0, 4, note). Beats are quarter notes, which is what the
    note tools use; a meter on a different note value is reported, not
    silently reinterpreted."""
    try:
        numerator, denominator = str(meter).split("/")
        numerator, denominator = float(numerator), int(denominator)
    except Exception:
        return 4.0, 4, f"could not parse meter {meter!r}; assuming 4/4"
    if denominator == 4:
        return numerator, denominator, None
    # e.g. 6/8: quarter-note beats per bar = numerator * 4 / denominator
    return (numerator * 4.0 / denominator, denominator,
            f"{meter} expressed as {numerator * 4.0 / denominator:g} "
            "quarter-note beats per bar")


# ============ WRITE ============

class CreateTrack(BaseModel):
    name: str = Field(description="Track name, e.g. 'Chords' or 'Drums'")
    instrument_id: Optional[str] = Field(
        default=None,
        description="Installed instrument id from list_instruments. Choose one "
                    "that fits the requested role; omit only for the GM fallback.")
    preset: Optional[str] = Field(
        default=None,
        description="Optional preset name advertised by list_instruments")


class InstrumentSearch(BaseModel):
    query: Optional[str] = Field(
        default=None,
        description="Optional case-insensitive filter such as piano, bass, "
                    "drums, strings, synth, or a plugin maker")


@registry.register(
    "list_instruments",
    "List every instrument plugin currently installed and scanned by Ardour, "
    "including available presets. Use this before creating an instrument track "
    "so you can choose the best sound for the musical role.",
    InstrumentSearch)
def list_instruments(args, ctx):
    instruments = ctx.bridge.list_instruments()
    if args.query:
        q = args.query.casefold()
        instruments = [
            i for i in instruments
            if q in " ".join(str(i.get(k, "")) for k in
                             ("name", "creator", "category", "type")).casefold()
        ]
    out = {"instruments": instruments, "count": len(instruments)}
    if instruments and not any(i.get("drum_kit") for i in instruments):
        out["note"] = ("No drum kit is installed: drum notes on these instruments "
                       "play as pitched tones. Tell the user before making drums; "
                       "AVL Drumkits (Debian/Ubuntu: apt install avldrums.lv2, then "
                       "restart Ardour) gives a real kit.")
    return out


@registry.register("create_midi_track",
                   "Create a new audible MIDI instrument track. Select an "
                   "installed instrument with list_instruments first. A drum "
                   "kit track starts with its fader a few dB down "
                   "(starting_gain_db) so bass and chords sit audibly under it. "
                   "Returns track_id and action_id (undoable).",
                   CreateTrack, mutates=True)
def create_midi_track(args, ctx):
    ctx.bridge.last_created_track = None
    track_id, action_id = ctx.bridge.create_midi_track(
        args.name, args.instrument_id, args.preset)
    out = {"track_id": track_id, "action_id": action_id,
           "instrument_id": args.instrument_id, "preset": args.preset}
    loaded = getattr(ctx.bridge, "last_created_track", None)
    if loaded:
        # What was actually loaded. requested_id keeps what was asked for, and
        # the bridge's note (no GM synth, no drum kit, drum channel) reaches the
        # agent instead of being dropped.
        out["requested_id"] = args.instrument_id
        out.update(loaded)
        if loaded.get("starting_gain_db") is not None:
            out["level_note"] = (
                f"The drum kit's fader starts at {loaded['starting_gain_db']:g} dB: "
                "its samples play several dB hotter than the synths Stem uses "
                "for bass and chords, so this keeps them audible under the "
                "drums. set_track_gain changes it.")
    return out


class NoteSpec(BaseModel):
    pitch: int = Field(ge=0, le=127)
    start_beat: float = Field(ge=0)
    length_beats: float = Field(gt=0)
    velocity: int = Field(default=100, ge=1, le=127)
    channel: int = Field(default=0, ge=0, le=15,
                         description="MIDI channel 0-15 (9 = GM drums). On a drum "
                                     "track use 9 unless create_midi_track said "
                                     "drum_channel 'any'")


class InsertNotes(BaseModel):
    track_id: str
    notes: List[NoteSpec]
    start_beat: float = Field(default=0.0, ge=0,
                              description="Offset added to every note")


def _insert(ctx, track_id, notes, start_beat=None):
    """Insert through the bridge and say what happened to notes that landed
    exactly on a note already there (same pitch and tick, any channel): the
    new one replaced it rather than sounding the same note twice. Returns
    (action_id, extra fields for the tool result)."""
    ctx.bridge.last_insert = None
    if start_beat is None:
        action_id = ctx.bridge.insert_midi_notes(track_id, notes)
    else:
        action_id = ctx.bridge.insert_midi_notes(track_id, notes, start_beat)
    info = getattr(ctx.bridge, "last_insert", None) or {}
    replaced = int(info.get("replaced_same_onset") or 0)
    near = int(info.get("replaced_near_onset") or 0)
    in_call = int(info.get("duplicates_in_call") or 0)
    extra = {}
    if replaced or in_call or near:
        extra["replaced_existing"] = replaced + near
        parts = []
        if replaced:
            parts.append(f"{replaced} note(s) landed on a note already there (same pitch "
                         "and start) and replaced it")
        if near:
            extra["replaced_near_onset"] = near
            parts.append(f"{near} note(s) landed within 0.02 beats of the same note already "
                         "there (a humanized or nudged hit) and replaced it; to layer a flam on "
                         "purpose, write both strokes in one call")
        if in_call:
            parts.append(f"{in_call} note(s) in this call repeated another one's pitch and "
                         "start and were written once")
        extra["note"] = ("; ".join(parts) + ". Two identical notes at once would sound as "
                         "one louder hit, so nothing is doubled.")
    extra.update(tail_trim_report(info))
    return action_id, extra


def tail_trim_report(info) -> dict:
    """Fields for a tool result when the bridge trimmed tails that poked a
    hair (under a 16th note) past their region's end instead of growing the
    region a whole bar, which would have pushed every later loop copy off the
    bar grid."""
    info = info or {}
    out = {}
    trimmed = int(info.get("tails_trimmed") or 0)
    if trimmed:
        out.update({"tails_trimmed": trimmed,
                    "tail_note": (f"{trimmed} note(s) ended less than a 16th past the end of "
                                  "their region and were shortened to end with it, so the "
                                  "region keeps its length and loop copies stay on the bar "
                                  "grid. Notes that start past the end still grow the region.")})
    made = int(info.get("new_region_past_hidden") or 0)
    cut = int(info.get("tails_cut_at_hidden") or 0)
    if made or cut:
        parts = []
        if made:
            out["new_regions"] = made
            parts.append(f"{made} new region(s) were made for the notes past the end of a "
                         "region that could not grow")
        if cut:
            out["tails_cut"] = cut
            parts.append(f"{cut} note(s) running past that end were cut there, as they "
                         "would only sound up to it")
        out["region_note"] = ("; ".join(parts) + ". That region's MIDI is shared with "
                              "another region (the other half of a split, or a copy of "
                              "one) or holds notes trimmed off its end, and growing it "
                              "would have brought those notes back or doubled them.")
    return out


@registry.register("insert_midi_notes",
                   "Insert explicit MIDI notes on a track (undoable). For chords/"
                   "progressions/patterns prefer the theory tools instead.",
                   InsertNotes, mutates=True)
def insert_midi_notes(args, ctx):
    notes = [MidiNote(pitch=n.pitch, start_beat=n.start_beat,
                      length_beats=n.length_beats, velocity=n.velocity,
                      channel=n.channel)
             for n in args.notes]
    action_id, extra = _insert(ctx, args.track_id, notes, args.start_beat)
    # verify
    after = ctx.bridge.get_midi_notes(args.track_id)
    return {"action_id": action_id, "inserted": len(notes),
            "track_note_count": len(after), **extra}


class SetTempo(BaseModel):
    bpm: float = Field(gt=20, lt=400)


@registry.register("set_tempo",
                   "Set session tempo in BPM (undoable). Notes, MIDI regions and "
                   "volume/pan curves keep their beats. Audio regions keep their "
                   "time in seconds, as Ardour keeps them; the result lists any "
                   "that now start on another beat.",
                   SetTempo, mutates=True)
def set_tempo(args, ctx):
    out = {"action_id": ctx.bridge.set_tempo(args.bpm), "bpm": args.bpm}
    # what the live bridge reports about the timeline (ArdourBridge keeps it)
    detail = getattr(ctx.bridge, "last_set_tempo", None) or {}
    kept = detail.get("automation_kept_on_beat") or []
    if isinstance(kept, list) and kept:
        out["curves_kept_on_beat"] = [f"{k.get('parameter')} on {k.get('track')}" for k in kept]
    off = detail.get("audio_regions_off_beat") or []
    if isinstance(off, list) and off:
        out["audio_regions_off_beat"] = off
        out["audio_note"] = (
            f"{len(off)} audio region(s) kept their time in seconds, so they now "
            "start on another beat (was_beat -> now_beat). Audio is not stretched. "
            "Tell the user; move_region puts one back on its bar if they want.")
    return out


class SetMeter(BaseModel):
    meter: str = Field(description="Time signature, e.g. '3/4' (waltz), '6/8', "
                                   "'4/4', '5/4', '7/8'")


@registry.register(
    "set_meter",
    "Set the session's time signature (undoable). Call this first for a "
    "waltz (3/4), a 6/8 groove or any odd meter, before writing notes: bar "
    "lines, the bars of insert_drum_pattern, a chord a bar, and the size of "
    "new regions and loop copies all follow the meter. Notes keep their "
    "beats (beats are quarter notes), so bar N starts at beat "
    "(N-1) * beats_per_bar.",
    SetMeter, mutates=True)
def set_meter(args, ctx):
    try:
        num_s, den_s = str(args.meter).replace(" ", "").split("/")
        num, den = int(num_s), int(den_s)
    except Exception:
        raise ValueError(f"meter must look like '3/4' or '6/8', not {args.meter!r}")
    before = ctx.bridge.get_session_overview()
    action_id = ctx.bridge.set_meter(num, den)
    bpb, _, meter_note = _parse_meter(f"{num}/{den}")
    out = {"action_id": action_id, "meter": f"{num}/{den}",
           "previous_meter": before.meter, "beats_per_bar": bpb,
           "bars": f"bar N starts at beat (N-1) * {bpb:g}"}
    if meter_note:
        out["note"] = meter_note
    # MIDI regions made under the old meter keep their length; a loop copy of
    # one that is not a whole number of new bars lands off the bar lines
    off = []
    for t in before.tracks:
        if t.kind != "midi":
            continue
        try:
            regs = ctx.bridge.get_regions(t.track_id)
        except Exception:
            continue
        for r in regs:
            length = float(r.get("length_beats") or 0)
            pos = float(r.get("position_beat") or 0)
            if length <= 0:
                continue
            if abs(length / bpb - round(length / bpb)) > 1e-6 or \
                    abs(pos / bpb - round(pos / bpb)) > 1e-6:
                off.append({"track_id": t.track_id, "region_id": r.get("region_id"),
                            "position_beat": pos, "length_beats": length})
    if off:
        out["regions_off_bar"] = off
        out["regions_note"] = (
            f"{len(off)} existing MIDI region(s) do not start or end on a "
            f"{num}/{den} bar line, so copies of them would drift against the "
            "bars. Rewrite those parts in the new meter, or tell the user.")
    return out


class SetGain(BaseModel):
    track_id: str
    gain_db: float = Field(ge=-60, le=12)


@registry.register("set_track_gain", "Set track gain in dB (undoable).",
                   SetGain, mutates=True)
def set_track_gain(args, ctx):
    return {"action_id": ctx.bridge.set_track_gain(args.track_id, args.gain_db)}


class SetMute(BaseModel):
    track_id: str
    muted: bool


@registry.register("set_track_mute", "Mute or unmute a track (undoable).",
                   SetMute, mutates=True)
def set_track_mute(args, ctx):
    return {"action_id": ctx.bridge.set_track_mute(args.track_id, args.muted)}


class AddMarker(BaseModel):
    name: str
    position_seconds: float = Field(ge=0)


@registry.register("add_marker", "Add a location marker (undoable).",
                   AddMarker, mutates=True)
def add_marker(args, ctx):
    return {"action_id": ctx.bridge.add_marker(args.name, args.position_seconds)}


# ============ TRANSPORT ============

@registry.register("transport_play", "Start playback.", Empty)
def transport_play(args, ctx):
    ctx.bridge.transport_play()
    return {"playing": True}


@registry.register("transport_stop", "Stop playback.", Empty)
def transport_stop(args, ctx):
    ctx.bridge.transport_stop()
    return {"playing": False}


# ============ UNDO ============

class UndoArgs(BaseModel):
    action_id: Optional[str] = Field(
        default=None, description="Undo back to this action; None = last action")


@registry.register(
    "undo",
    "Undo a previous action by action_id (or the last one) AND check it "
    "worked: Stem re-reads the session and reports whether it really came "
    "back to the state before that action. Trust the 'restored' field, not "
    "the fact that the call returned.",
    UndoArgs)
def undo(args, ctx):
    """Undo, then verify.

    The bridge's undo is a request, not a guarantee. On a live Ardour it maps
    to Editor:undo(1), which pops whatever Ardour last recorded — and a Stem
    mutation that never created an undo record (a fader move, a tempo write)
    is not on that stack at all, so the pop takes the *user's* previous edit
    instead. That failure is silent unless somebody looks, so this tool looks:
    it fingerprints the session before and after and compares the result with
    the fingerprint taken before the action being undone.
    """
    bridge = ctx.bridge
    journal = journal_for(bridge)
    entry = journal.get(args.action_id)
    watching = verification_enabled()
    scope = sorted(set((entry.before.get("notes", {}) if entry else {}))
                   | set((entry.after.get("notes", {}) if entry else {}))
                   | set((entry.before.get("regions", {}) if entry else {}))
                   | set((entry.after.get("regions", {}) if entry else {}))
                   | set((entry.before.get("automation", {}) if entry else {}))
                   | set((entry.after.get("automation", {}) if entry else {})))
    before_undo = fingerprint(bridge, scope) if watching else None

    ok = bridge.undo(args.action_id)
    result = {"undone": ok}
    if not ok:
        why = getattr(bridge, "last_undo_error", None)
        result["note"] = (f"the bridge refused the undo: {why}" if why else
                          "the bridge refused the undo — unknown action_id, "
                          "or nothing left on the undo stack")
        return result
    if not watching:
        return result

    after_undo = fingerprint(bridge, scope)
    moved = diff(before_undo, after_undo)
    result["changes"] = moved["details"]
    if not moved["changed"] and moved.get("checked"):
        result["restored"] = False
        result["warning"] = (
            "undo reported success but nothing in the session changed — the "
            "action was probably never on the DAW's undo stack")
        return result
    if entry is None:
        result["restored"] = None
        result["note"] = ("no fingerprint on file for that action, so Stem "
                          "cannot confirm what came back")
        return result

    drift = diff(entry.before, after_undo)
    result["restored"] = not drift["changed"]
    if drift["changed"]:
        result["unexpected"] = drift["details"]
        result["warning"] = (
            "the session did not come back to its state before that action — "
            "the undo may have reverted something else. Check the session "
            "before making more changes.")
    journal.forget_from(entry)
    return result


# ============ AUDIO HEALTH ============

@registry.register(
    "diagnose_audio",
    "Diagnose why playback may be silent: checks the audio engine, master bus "
    "routing to hardware, transport, and whether tracks have a working "
    "instrument. Call this FIRST whenever the user says they can't hear "
    "anything, then explain the most likely cause.",
    Empty)
def diagnose_audio(args, ctx):
    return ctx.bridge.diagnose_audio()


@registry.register(
    "make_tracks_audible",
    "Fix silent MIDI tracks so they produce sound on play. MIDI needs an "
    "instrument; a MIDI track with no synth (or a bare a-fluidsynth that has "
    "no soundfont loaded) is silent. This adds or replaces the synth with the "
    "built-in audible one. Use when the user generated notes but hears "
    "nothing. NOTE: this one is NOT undoable from Stem — it replaces plugins "
    "on the track. Say so before using it on a track the user has already "
    "set up by hand.",
    Empty, mutates=True)
def make_tracks_audible(args, ctx):
    """Declared mutating on purpose.

    It swaps instrument plugins on existing tracks — a real, user-visible
    mutation — and the bridge gives back no action_id for it. Registering it
    as read-only (as it was) meant the registry never checked it and the
    result never told anyone the change could not be undone. It now returns
    an explicit undo verdict instead of a comfortable silence.
    """
    result = dict(ctx.bridge.fix_silent_instruments() or {})
    if "action_id" not in result:
        result.setdefault(
            "undo_note",
            "plugin swaps are not on Stem's undo journal, and Ardour's own "
            "undo (Ctrl/Cmd-Z) does not cover plugin changes either; reverse "
            "this by re-adding the old plugin by hand")
    return result


# ============ MUSIC INTELLIGENCE (deterministic theory) ============

class ProgressionArgs(BaseModel):
    track_id: str
    key: str = Field(description="Root note, e.g. 'C', 'F#', 'Bb'")
    progression: str = Field(
        description=f"One of: {', '.join(ChordProgression.COMMON_PROGRESSIONS.keys())}")
    octave: int = Field(default=4, ge=1, le=7)
    beats_per_chord: Optional[float] = Field(
        default=None, gt=0,
        description="Omitted: one bar of the session meter (4 in 4/4, 3 in 3/4 and 6/8)")
    start_beat: float = Field(default=0.0, ge=0)
    velocity: int = Field(default=90, ge=1, le=127)


@registry.register(
    "insert_chord_progression",
    "Place a chord progression on a MIDI track using real music theory — "
    "correct voicings in key, no guessed notes. Undoable.",
    ProgressionArgs, mutates=True)
def insert_chord_progression(args, ctx):
    prog = ChordProgression.from_progression_name(args.progression,
                                                  _root_index(args.key))
    notes = []
    beat = args.start_beat
    chord_names = []
    per_chord = args.beats_per_chord or _bar_beats(ctx)
    for chord, _duration in prog.chords:
        chord.octave = args.octave
        chord_names.append(chord.get_name())
        for n in chord.get_notes():
            notes.append(MidiNote(pitch=n.midi_note, start_beat=beat,
                                  length_beats=per_chord,
                                  velocity=args.velocity))
        beat += per_chord
    action_id, extra = _insert(ctx, args.track_id, notes)
    after = ctx.bridge.get_midi_notes(args.track_id)
    return {"action_id": action_id, "chords": chord_names,
            "notes_inserted": len(notes), "track_note_count": len(after),
            "total_beats": beat - args.start_beat, **extra}


class ChordArgs(BaseModel):
    track_id: str
    root: str
    chord_type: str = Field(
        description=f"One of: {', '.join(c.value for c in ChordType)}")
    octave: int = Field(default=4, ge=1, le=7)
    start_beat: float = Field(default=0.0, ge=0)
    length_beats: Optional[float] = Field(
        default=None, gt=0,
        description="Omitted: one bar of the session meter (4 in 4/4, 3 in 3/4 and 6/8)")
    velocity: int = Field(default=90, ge=1, le=127)


@registry.register("insert_chord",
                   "Place a single chord (correct voicing) on a track. Undoable.",
                   ChordArgs, mutates=True)
def insert_chord(args, ctx):
    chord = Chord(_root_index(args.root), ChordType(args.chord_type), args.octave)
    length = args.length_beats or _bar_beats(ctx)
    notes = [MidiNote(pitch=n.midi_note, start_beat=args.start_beat,
                      length_beats=length, velocity=args.velocity)
             for n in chord.get_notes()]
    action_id, extra = _insert(ctx, args.track_id, notes)
    return {"action_id": action_id, "chord": chord.get_name(),
            "pitches": [n.pitch for n in notes], **extra}


class ScaleQuery(BaseModel):
    root: str
    scale_type: str = Field(
        description=f"One of: {', '.join(s.value for s in ScaleType)}")
    octave: int = Field(default=4, ge=0, le=8)


@registry.register("get_scale_notes",
                   "Look up the notes of a scale (read-only theory reference).",
                   ScaleQuery)
def get_scale_notes(args, ctx):
    scale = Scale(_root_index(args.root), ScaleType(args.scale_type))
    notes = scale.get_notes(args.octave)
    return {"notes": [{"name": n.name, "pitch": n.midi_note} for n in notes]}


class DrumArgs(BaseModel):
    track_id: str
    style: str = Field(
        description=f"One of: {', '.join(DrumPattern.PATTERNS.keys())}. "
                    "waltz is written in 3/4 and six_eight in 6/8; the rest "
                    "are 4/4 grooves")
    bars: int = Field(default=4, ge=1, le=64,
                      description="Bars of the session meter")
    start_beat: float = Field(default=0.0, ge=0)


@registry.register("insert_drum_pattern",
                   "Place a drum pattern (GM drum mapping) on a MIDI track, "
                   "`bars` bars of the session meter. Undoable.",
                   DrumArgs, mutates=True)
def insert_drum_pattern(args, ctx):
    overview = ctx.bridge.get_session_overview()
    pattern = DrumPattern.from_preset(args.style, overview.tempo)
    bpb, _, _ = _parse_meter(overview.meter)
    bar_steps = int(round(bpb * 4))
    own = DrumPattern.PATTERN_METERS.get(args.style, "4/4")
    meter_note = None
    if pattern.steps > bar_steps:
        pattern.fit_to_bar(bar_steps)
        meter_note = (f"{args.style} is a {own} groove; each bar was cut to its "
                      f"first {bpb:g} beats to fit {overview.meter}. waltz (3/4) "
                      "and six_eight (6/8) are written for three-beat bars.")
    elif pattern.steps < bar_steps:
        raise ValueError(
            f"{args.style} is a {own} pattern ({pattern.steps // 4} beats a bar) and "
            f"the session is in {overview.meter} ({bpb:g} beats a bar), so every bar "
            f"would end with a gap. Call set_meter {own} first, or pick a "
            f"{overview.meter} style.")
    elif own != overview.meter and _parse_meter(own)[0] == bpb:
        meter_note = f"{args.style} is written for {own}; the session is {overview.meter}."
    theory_notes = pattern.to_midi_notes(bars=args.bars)
    sec_per_beat = 60.0 / overview.tempo
    notes = [MidiNote(pitch=n.midi_note,
                      start_beat=n.start_time / sec_per_beat,
                      length_beats=max(n.duration / sec_per_beat, 0.1),
                      velocity=n.velocity, channel=9)
             for n in theory_notes]
    action_id, extra = _insert(ctx, args.track_id, notes, args.start_beat)
    out = {"action_id": action_id, "style": args.style,
           "notes_inserted": len(notes), "bars": args.bars,
           "meter": overview.meter, "total_beats": args.bars * bpb, **extra}
    if meter_note:
        out["meter_note"] = meter_note
    return out


class BasslineArgs(BaseModel):
    track_id: str
    key: str
    progression: str = Field(
        description=f"One of: {', '.join(ChordProgression.COMMON_PROGRESSIONS.keys())}")
    style: str = Field(default="pulse",
                       description="pulse | walking | syncopated | bounce | driving")
    octave: int = Field(default=2, ge=0, le=4)
    beats_per_chord: Optional[float] = Field(
        default=None, gt=0,
        description="Omitted: one bar of the session meter (4 in 4/4, 3 in 3/4 and 6/8)")
    start_beat: float = Field(default=0.0, ge=0)


@registry.register("insert_bassline",
                   "Generate a bassline following a chord progression. Undoable.",
                   BasslineArgs, mutates=True)
def insert_bassline(args, ctx):
    prog = ChordProgression.from_progression_name(args.progression,
                                                  _root_index(args.key))
    notes = []
    beat = args.start_beat
    per_chord = args.beats_per_chord or _bar_beats(ctx)
    for chord, _duration in prog.chords:
        root_pitch = (args.octave + 1) * 12 + chord.root_note
        if args.style == "pulse":
            steps = [(i * 1.0, 0.9) for i in range(int(per_chord))]
        elif args.style == "walking":
            steps = [(i * 1.0, 1.0) for i in range(int(per_chord))]
        elif args.style == "syncopated":
            steps = [(0.0, 1.0), (1.5, 0.5), (2.5, 0.5), (3.0, 1.0)]
        elif args.style == "bounce":
            steps = [(0.0, 0.5), (0.5, 0.5), (2.0, 0.5), (2.5, 0.5)]
        else:  # driving
            steps = [(i * 0.5, 0.45) for i in range(int(per_chord * 2))]
        for offset, length in steps:
            if offset < per_chord:
                notes.append(MidiNote(pitch=root_pitch, start_beat=beat + offset,
                                      length_beats=length, velocity=100))
        beat += per_chord
    action_id, extra = _insert(ctx, args.track_id, notes)
    return {"action_id": action_id, "notes_inserted": len(notes), **extra}


# ============ ANALYSIS (deterministic — reads existing material) ============

class DetectKeyArgs(BaseModel):
    track_id: Optional[str] = Field(
        default=None,
        description="Analyse one track; omit to analyse every MIDI track in "
                    "the session together")


@registry.register(
    "detect_key",
    "Work out what key the existing material is in (Krumhansl-Schmuckler "
    "profile matching over the notes actually in the session — deterministic, "
    "no guessing). Call this before writing new parts so what you add is in "
    "key with what is already there. Returns confidence and the runners-up; "
    "low confidence means the material is ambiguous, say so rather than "
    "asserting a key.",
    DetectKeyArgs)
def detect_key(args, ctx):
    notes, tracks, skipped = _collect_notes(ctx, args.track_id)
    if not notes:
        return {"detected": False,
                "reason": "no MIDI notes found to analyse",
                "tracks_analysed": tracks, "tracks_skipped": skipped}
    result = analysis.detect_key(notes)
    result["tracks_analysed"] = tracks
    if skipped:
        result["tracks_skipped"] = skipped
    return result


class DetectChordsArgs(BaseModel):
    track_id: Optional[str] = Field(
        default=None,
        description="Analyse one track; omit to analyse every MIDI track")
    segment_beats: float = Field(
        default=4.0, gt=0,
        description="Length of each analysis window in beats — one bar of 4/4 "
                    "is 4.0, half-bar changes are 2.0")
    key: Optional[str] = Field(
        default=None,
        description="Root of the key for roman numerals, e.g. 'C', 'F#'. "
                    "Omitted: the key is detected from the same notes.")


@registry.register(
    "detect_chords",
    "Name the chords in existing material, window by window, with roman "
    "numerals in the detected (or given) key. Deterministic: chords are "
    "matched against the same chord vocabulary the write tools place, so "
    "anything named here can be re-voiced or extended exactly.",
    DetectChordsArgs)
def detect_chords(args, ctx):
    notes, tracks, skipped = _collect_notes(ctx, args.track_id)
    if not notes:
        return {"segments": [], "count": 0,
                "reason": "no MIDI notes found to analyse",
                "tracks_analysed": tracks}
    if args.key:
        tonic = _root_index(args.key)
        key_source = "given"
        key_name = NOTE_NAMES[tonic]
        key_scale = None
        key_confidence = None
    else:
        detected = analysis.detect_key(notes)
        tonic = detected.get("tonic_pitch_class")
        key_source = "detected"
        key_name = detected.get("key")
        key_scale = detected.get("scale")
        key_confidence = detected.get("confidence")
    segments = analysis.detect_chords(notes, args.segment_beats, tonic)
    return {
        "segments": segments,
        "count": len(segments),
        "progression": [s["chord"] for s in segments if s.get("chord")],
        "roman": [s.get("roman") for s in segments if s.get("roman")],
        "key": key_name,
        "key_scale": key_scale,
        "key_source": key_source,
        "key_confidence": key_confidence,
        "segment_beats": args.segment_beats,
        "tracks_analysed": tracks,
        "tracks_skipped": skipped or None,
    }


def _collect_notes(ctx, track_id: Optional[str]):
    """Notes from one track, or from every MIDI track in the session.

    Returns (notes, tracks_read, tracks_skipped). A track that cannot be read
    is reported in tracks_skipped with the reason instead of being dropped —
    an analysis over half the session that claims to cover all of it is worse
    than one that says what it missed.
    """
    if track_id:
        return list(ctx.bridge.get_midi_notes(track_id)), [track_id], []
    overview = ctx.bridge.get_session_overview()
    notes, read, skipped = [], [], []
    for track in overview.tracks:
        if track.kind != "midi":
            continue
        try:
            notes.extend(ctx.bridge.get_midi_notes(track.track_id))
            read.append(track.track_id)
        except Exception as e:
            skipped.append({"track_id": track.track_id, "reason": str(e)})
    return notes, read, skipped
