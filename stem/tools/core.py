"""Core tools: session read/write, MIDI, theory-backed music intelligence.

The model picks intent (key, style, mood); deterministic theory code picks
the actual pitches. The LLM never free-hands raw note numbers for harmonic
material unless explicitly placing user-specified notes.
"""
from typing import List, Optional
from pydantic import BaseModel, Field, model_validator

from .registry import ToolRegistry
from .verification import (RINGING_WARNING, diff, fingerprint, journal_for,
                           verification_enabled)
from ..bridge.base import MidiNote
from ..theory import (
    Scale, ScaleType, Chord, ChordType, ChordProgression,
    DrumPattern, PatternLibrary,
)
from ..theory import analysis
from ..theory import grooves, chords as chord_theory, basslines
from .. import sounds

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


def _track_out(t) -> dict:
    out = {"track_id": t.track_id, "name": t.name, "kind": t.kind,
           "instrument": _instrument_of(t),
           "muted": t.muted, "soloed": t.soloed,
           "gain_db": t.gain_db, "pan": t.pan}
    # routing, where the bridge reports it: what the output feeds and the
    # aux sends (level_db None = -inf)
    if getattr(t, "output", None) is not None:
        out["output"] = list(t.output)
    if getattr(t, "sends", None):
        out["sends"] = [dict(x) for x in t.sends]
    return out


@registry.register("get_session_overview",
                   "Read the current DAW session: tempo, meter, tracks (with "
                   "the instrument each plays, pan, mute, solo, what each "
                   "output feeds and its aux sends), buses, markers, playhead.",
                   Empty)
def get_session_overview(args, ctx):
    s = ctx.bridge.get_session_overview()
    out = {
        "name": s.name, "tempo": s.tempo, "meter": s.meter,
        # quarter-note beats per bar: bar N starts at beat (N-1) * this
        "beats_per_bar": _parse_meter(s.meter)[0],
        "playhead_seconds": s.playhead_seconds,
        "tracks": [_track_out(t) for t in s.tracks],
        "markers": s.markers,
    }
    changes = list(getattr(s, "meter_changes", None) or [])
    if changes:
        out["meter_changes"] = changes
        first = changes[0]
        out["meter_warning"] = (
            f"the meter changes to {first.get('meter')} at bar {first.get('bar')} (beat "
            f"{first.get('beat')}), set in Ardour. Stem counts every bar in the first "
            f"meter ({s.meter}), so bar numbers, 'a chord a bar' and drum-pattern bars "
            "from there on are off: place notes there by beat, not by bar")
    buses = [b for b in (getattr(s, "buses", None) or []) if isinstance(b, dict)]
    if buses:
        out["buses"] = [{k: b.get(k) for k in ("bus_id", "gain_db", "muted", "inputs",
                                                "sent_from", "sends", "feeds")
                         if b.get(k) not in (None, [])}
                        for b in buses]
    return out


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
                    "drums, strings, synth, rhodes, organ, pad, or a plugin maker; "
                    "also matches preset names")


#: an instrument with more presets than this lists the first ones and the
#: count; ZynAddSubFX alone has 1,150, which buried every other instrument
#: (and the agent's context) under one entry
PRESETS_SHOWN = 30


@registry.register(
    "list_instruments",
    "List every instrument plugin currently installed and scanned by Ardour, "
    "including available presets. Use this before creating an instrument track "
    "so you can choose the best sound for the musical role.",
    InstrumentSearch)
def list_instruments(args, ctx):
    instruments = [dict(i) for i in ctx.bridge.list_instruments()]
    if args.query:
        q = args.query.casefold()
        hits = []
        for i in instruments:
            own = q in " ".join(str(i.get(k, "")) for k in
                                ("name", "creator", "category", "type")).casefold()
            presets = [p for p in i.get("presets") or [] if q in str(p).casefold()]
            if own:
                hits.append(i)
            elif presets:
                # matched through its presets: show just those
                i["presets"] = presets
                i["matched_presets"] = len(presets)
                hits.append(i)
        instruments = hits
    for i in instruments:
        sounds.annotate(i)
        presets = i.get("presets") or []
        if len(presets) > PRESETS_SHOWN:
            i["presets_total"] = len(presets)
            i["presets"] = presets[:PRESETS_SHOWN]
            i["presets_note"] = ("first %d of %d; list_instruments with a query (e.g. "
                                 "'rhodes', 'bass', 'pad') finds the rest by name"
                                 % (PRESETS_SHOWN, len(presets)))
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
        comp = sounds.sounding_offset(loaded.get("instrument_id") or args.instrument_id,
                                      loaded.get("preset") or args.preset)
        if comp:
            n = abs(comp) // 12
            out["sounding_octaves"] = comp // 12
            out["sounding_note"] = (
                f"this sound plays {n} octave{'s' if n > 1 else ''} "
                f"{'under' if comp < 0 else 'over'} the written note (measured). "
                "insert_bassline and insert_chords write it shifted so it sounds "
                "where you mean; notes you write yourself need the shift too")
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
    extra = dedupe_report(info)
    extra.update(tail_trim_report(info))
    return action_id, extra


def dedupe_report(info) -> dict:
    """Fields for a tool result when new notes replaced notes already there
    (same pitch at, or within 0.02 beats of, the same start) or repeated each
    other in one call (insert_midi_notes and replace_midi_notes both apply
    this rule)."""
    info = info or {}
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
    return extra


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
    bar: Optional[int] = Field(default=None, ge=1,
                               description="Bar number (1 = the start). Preferred: it "
                                           "follows the session's tempo and meter")
    beat: Optional[float] = Field(default=None, ge=0,
                                  description="Position in beats from the start (0 = bar 1)")
    position_seconds: Optional[float] = Field(default=None, ge=0,
                                              description="Position in seconds (only when "
                                                          "a time is meant, not a bar)")


@registry.register("add_marker",
                   "Add a named location marker at a bar, a beat or a time in seconds "
                   "(undoable). Give bar or beat for song sections: Ardour's tempo map "
                   "places it, and set_tempo keeps markers on their beat.",
                   AddMarker, mutates=True)
def add_marker(args, ctx):
    given = [k for k in ("bar", "beat", "position_seconds") if getattr(args, k) is not None]
    if len(given) != 1:
        return {"error": "add_marker takes exactly one of bar, beat or position_seconds"}
    beat = args.beat
    if args.bar is not None:
        meter = ctx.bridge.get_session_overview().meter or "4/4"
        beat = (args.bar - 1) * _parse_meter(meter)[0]
    if beat is not None:
        action_id = ctx.bridge.add_marker(args.name, position_beats=beat)
    else:
        action_id = ctx.bridge.add_marker(args.name, args.position_seconds)
    out = {"action_id": action_id}
    where = getattr(ctx.bridge, "last_marker", None) or {}
    if where.get("beat") is not None:
        out["beat"] = where["beat"]
    if where.get("position") is not None:
        out["position_seconds"] = round(where["position"], 4)
    return out


# ============ TRANSPORT ============

class TransportPlay(BaseModel):
    from_beat: Optional[float] = Field(
        None, ge=0,
        description="Start playback here (a session beat, e.g. 288 for the peak) "
                    "instead of from the session start. Leave empty to play from the "
                    "start, as before.")


@registry.register("transport_play",
                   "Start playback: from the session start, or from_beat (play the "
                   "drop, the breakdown, any section).", TransportPlay)
def transport_play(args, ctx):
    # 2026-11-03: playback always restarted at 0 (the bridge's LocateRoll), so
    # an agent could not play the section it had just made. from_beat locates
    # first and then rolls from there.
    if args.from_beat is None:
        ctx.bridge.transport_play()
        return {"playing": True}
    tempo = ctx.bridge.get_session_overview().tempo or 120.0
    seconds = args.from_beat * 60.0 / tempo
    ctx.bridge.locate(seconds)
    ctx.bridge.transport_play(from_start=False)
    return {"playing": True, "from_beat": args.from_beat,
            "from_seconds": round(seconds, 3)}


@registry.register("transport_stop", "Stop playback.", Empty)
def transport_stop(args, ctx):
    ctx.bridge.transport_stop()
    return {"playing": False}


# ============ SAVE ============

SNAPSHOT_ILLEGAL = "/\\:;"   # Session::session_name_is_legal


class SaveSession(BaseModel):
    snapshot: Optional[str] = Field(
        None, max_length=120,
        description="Optional snapshot name, e.g. 'before drop rework'. Saved "
                    "beside the session as <name>.ardour WITHOUT switching to "
                    "it: you keep working on (and later saves go to) the "
                    "current version. Leave empty for a plain save.")
    overwrite: bool = Field(
        False, description="Replace an existing snapshot of that name.")


@registry.register(
    "save_session",
    "Save the Ardour session to disk (Ctrl+S), or keep a named snapshot of "
    "it to come back to. Does not change the music and does not touch undo: "
    "everything undoable before the save is still undoable after it. Use it "
    "when the user asks to save, and before a risky rework (snapshot='before "
    "...'). A snapshot that already exists is refused unless overwrite=true.",
    SaveSession)
def save_session(args, ctx):
    snap = (args.snapshot or "").strip()
    if snap.lower().endswith(".ardour"):
        snap = snap[:-len(".ardour")].rstrip()
    if args.snapshot is not None and not snap:
        raise ValueError("snapshot name is empty; leave it out for a plain save")
    bad = next((c for c in snap if c in SNAPSHOT_ILLEGAL), None)
    if bad:
        raise ValueError(f"a snapshot name cannot contain '{bad}'")
    if snap.startswith("."):
        raise ValueError("a snapshot name cannot start with '.' (it would be hidden)")
    r = ctx.bridge.save_session(snapshot=snap or None, overwrite=args.overwrite)
    r = dict(r or {})
    out = {"saved": True, "snapshot": r.get("snapshot") or snap or None}
    for k in ("session", "file", "is_snapshot", "replaced", "current_snapshot"):
        if r.get(k) not in (None, ""):
            out[k] = r[k]
    if out.get("is_snapshot"):
        out["note"] = (f"saved as snapshot '{out['snapshot']}'; still working on "
                       f"'{out.get('current_snapshot', 'the current version')}'. "
                       "Open the snapshot from Ardour's Snapshots list to go back to it. "
                       "This does not save the current version; a save_session "
                       "with no snapshot does.")
    out["undo_history"] = ("unchanged: saving does not change the session, and "
                           "everything undoable before the save still is")
    return out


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

    # "undo" with no id means the last TOOL call, all of it. A mixing tool
    # (add_master_chain, add_drive, add_riser, a filter sweep...) is many
    # bridge actions; popping only the newest took back one parameter of
    # twelve and then reported restored: false (found 2026-10-21 running
    # add_master_chain end to end through bridge_impl.lua).
    target = args.action_id
    if target is None and entry is not None and entry.action_id:
        target = entry.action_id
    ok = bridge.undo(target)
    result = {"undone": ok}
    if not ok:
        why = getattr(bridge, "last_undo_error", None)
        result["note"] = (f"the bridge refused the undo: {why}" if why else
                          "the bridge refused the undo — unknown action_id, "
                          "or nothing left on the undo stack")
        if (entry is not None and entry.action_id
                and entry.action_id in getattr(bridge, "_dead_ids", ())):
            # made before Ardour was restarted: it can never be undone, so
            # it must not stay on top of the tool journal either
            journal.forget_from(entry)
        return result
    if not watching:
        return result

    after_undo = fingerprint(bridge, scope)
    moved = diff(before_undo, after_undo)
    result["changes"] = moved["details"]
    if (not moved["changed"] and moved.get("checked") and entry is not None
            and not diff(entry.before, entry.after)["changed"]
            and not diff(entry.before, after_undo)["changed"]):
        # the action itself changed nothing ("set the tempo to 120" at 120),
        # so an undo that changes nothing has put everything back. Before
        # 2026-10-26 this said restored: false and "probably never on the
        # DAW's undo stack", which tells the agent to alarm the user.
        result["restored"] = True
        result["note"] = ("that action changed nothing, so there was nothing "
                          "to put back")
        journal.forget_from(entry)
        return result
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
    "nothing. One undo puts back what was there (on a bridge that journals "
    "it; the result says if not).",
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
    if ("action_id" not in result and result.get("ok") is not False
            and not result.get("count") and not result.get("fixed")):
        # every MIDI track already plays: nothing changed, nothing to undo
        result["noop"] = True
        result.setdefault("note", "every MIDI track already has an audible instrument")
    elif "action_id" not in result:
        result.setdefault(
            "undo_note",
            "this bridge did not journal the plugin swaps, and Ardour's own "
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


class ChordsArgs(BaseModel):
    track_id: str
    chords: str = Field(
        description="Chord symbols, bars split by '|', chords in a bar share it: "
                    "'Am9 | Dm9 | Fmaj7 Em7 | Dm9'. Reads m7, m9, m11, maj7, maj9, "
                    "maj7#11, 6/9, 7, 9, 11, 13, sus2/sus4, 7sus4, add9, dim7, "
                    "m7b5, 7#9, 7b9, slash bass (C/E); '%' repeats the bar")
    rhythm: str = Field(
        default="stabs",
        description="How the chords are played: " + ", ".join(chord_theory.CHORD_RHYTHMS)
                    + ". stabs = syncopated house stabs; offbeat = on the &s; "
                    "deep = long chord answered by pushes; sustain = pads")
    push: bool = Field(default=False,
                       description="Each chord change lands a 16th early, the "
                                   "'pushed' change of house keys")
    repeat_to_bars: Optional[int] = Field(
        default=None, ge=1, le=256,
        description="Loop the progression until this many bars are filled")
    low: int = Field(default=50, ge=24, le=96,
                     description="Lowest note of the voicings (50 = D3)")
    high: int = Field(default=74, ge=36, le=108,
                      description="Highest note of the voicings (74 = D5)")
    rootless: bool = Field(default=True,
                           description="Leave the root of 9th/11th/13th chords to "
                                       "the bass, as keyboard players do")
    velocity: int = Field(default=90, ge=1, le=127)
    gate: float = Field(default=1.0, gt=0.1, le=1.0,
                        description="Shorten every hit to this fraction (0.6 = tighter stabs)")
    start_beat: float = Field(default=0.0, ge=0)
    compensate_octave: bool = Field(
        default=True,
        description="Shift for instruments known to sound at another octave "
                    "(get it back with false)")


@registry.register(
    "insert_chords",
    "Play chords from chord symbols (Am9, Dm11, Fmaj7#11, C6/9...) voiced like "
    "a keyboard player: mid-range, rootless 9ths, smooth voice leading between "
    "chords, in a rhythm (house stabs, off-beat chops, pads, pushed changes). "
    "The lush-chord tool for house, soul, jazz and R&B keys. Undoable.",
    ChordsArgs, mutates=True)
def insert_chords(args, ctx):
    if args.high - args.low < 12:
        raise ValueError("low..high must span at least an octave")
    bpb = _bar_beats(ctx)
    prog = chord_theory.parse_progression(args.chords, bpb)
    comp = sounds.compensation(ctx, args.track_id)
    events = chord_theory.chord_events(
        prog, rhythm=args.rhythm, push=args.push, low=args.low, high=args.high,
        rootless=args.rootless, velocity=args.velocity, gate=args.gate,
        beats_per_bar=bpb, start_beat=0.0, repeat_to_bars=args.repeat_to_bars,
        transpose=comp["semitones"])
    notes = [MidiNote(pitch=e["pitch"], start_beat=e["start_beat"],
                      length_beats=e["length_beats"], velocity=e["velocity"])
             for e in events]
    action_id, extra = _insert(ctx, args.track_id, notes, args.start_beat)
    voicings, seen = [], set()
    prev = None
    for c, s, _l in prog:
        prev = chord_theory.voice(c, prev, args.low, args.high, args.rootless)
        if c.text not in seen:
            seen.add(c.text)
            voicings.append({"chord": c.text, "notes": prev})
    out = {"action_id": action_id, "chords": [c.text for c, _, _ in prog],
           "rhythm": args.rhythm, "push": args.push, "voicings": voicings,
           "notes_inserted": len(notes),
           "total_beats": max(e["start_beat"] + e["length_beats"] for e in events),
           **extra}
    if comp.get("note"):
        out["octave_note"] = comp["note"]
    return out


class StyleGuideArgs(BaseModel):
    style: str = Field(description="Genre the user asked for, e.g. 'deep house'")


@registry.register(
    "get_style_guide",
    "Before making a track in a genre, read its playbook: tempo, swing, keys, "
    "chord progressions, which INSTALLED instruments and presets to load for "
    "each part, the drum/bass/chord styles to use, the movement (filter "
    "sweeps, sidechain pump, builds), an arrangement and mix targets. Use it "
    "so the result sounds produced, not like a default beat.",
    StyleGuideArgs)
def get_style_guide(args, ctx):
    from .. import styles
    try:
        instruments = ctx.bridge.list_instruments()
    except Exception:
        instruments = []
    try:
        effects = ctx.bridge.list_effects()
    except Exception:
        effects = []
    return styles.guide(args.style, instruments, effects)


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
        description=f"One of: {', '.join(list(DrumPattern.PATTERNS.keys()) + grooves.styles())}. "
                    "waltz is written in 3/4 and six_eight in 6/8; the rest "
                    "are 4/4 grooves. The deep_house family (deep_house, "
                    "deep_house_minimal for intros, deep_house_shuffle, "
                    "deep_house_break for breakdowns, house_build into a drop) "
                    "has velocity dynamics, swing and 8-bar phrasing built in")
    bars: int = Field(default=4, ge=1, le=64,
                      description="Bars of the session meter")
    start_beat: float = Field(default=0.0, ge=0)
    swing: Optional[float] = Field(
        default=None, ge=0.5, le=75,
        description="Swing on the in-between 16ths, MPC-style percent: 50 "
                    "straight, 54-58 a house shuffle, 66 triplet feel (0.56 "
                    "also reads as 56%). Omitted: the style's own (deep_house 56)")
    phrasing: bool = Field(
        default=True,
        description="deep_house family: vary the bars (answering perc every "
                    "other bar, a turnaround in bar 4, a fill in bar 8) instead "
                    "of one bar copied")
    parts: Optional[List[str]] = Field(
        default=None,
        description="Only these lanes, e.g. ['kick','shaker'] for an intro: "
                    + ", ".join(grooves.DRUMS))
    exclude: Optional[List[str]] = Field(
        default=None, description="Leave these lanes out, e.g. ['kick'] for a breakdown")
    seed: int = Field(default=0, description="Different seed, different velocity spread")
    velocity_scale: float = Field(
        default=1.0, ge=0.1, le=1.5,
        description="Scale every velocity (0.8 = a softer take, e.g. a snare roll "
                    "that should not drown the riser); the dynamics stay")


@registry.register("insert_drum_pattern",
                   "Place a drum pattern (GM drum mapping) on a MIDI track, "
                   "`bars` bars of the session meter. Undoable.",
                   DrumArgs, mutates=True)
def insert_drum_pattern(args, ctx):
    overview = ctx.bridge.get_session_overview()
    if args.style in grooves.GROOVES:
        return _insert_groove(args, ctx, overview)
    if args.style not in DrumPattern.PATTERNS:
        raise ValueError(f"unknown style {args.style!r}; one of "
                         f"{', '.join(list(DrumPattern.PATTERNS) + grooves.styles())}")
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
    vs = getattr(args, "velocity_scale", 1.0) or 1.0
    notes = [MidiNote(pitch=n.midi_note,
                      start_beat=n.start_time / sec_per_beat,
                      length_beats=max(n.duration / sec_per_beat, 0.1),
                      velocity=max(1, min(127, int(round(n.velocity * vs)))), channel=9)
             for n in theory_notes]
    action_id, extra = _insert(ctx, args.track_id, notes, args.start_beat)
    out = {"action_id": action_id, "style": args.style,
           "notes_inserted": len(notes), "bars": args.bars,
           "meter": overview.meter, "total_beats": args.bars * bpb, **extra}
    if meter_note:
        out["meter_note"] = meter_note
    return out


def _insert_groove(args, ctx, overview):
    bpb, _, _ = _parse_meter(overview.meter)
    if abs(bpb - 4.0) > 1e-9:
        raise ValueError(f"{args.style} is a 4/4 groove and the session is in "
                         f"{overview.meter}; call set_meter 4/4 first")
    g = grooves.groove_notes(args.style, bars=args.bars, swing=args.swing,
                             phrasing=args.phrasing, parts=args.parts,
                             exclude=args.exclude, seed=args.seed)
    if not g["notes"]:
        raise ValueError("those parts leave nothing to play in " + args.style)
    vs = getattr(args, "velocity_scale", 1.0) or 1.0
    notes = [MidiNote(pitch=n["pitch"], start_beat=n["start_beat"],
                      length_beats=n["length_beats"],
                      velocity=max(1, min(127, int(round(n["velocity"] * vs)))),
                      channel=9) for n in g["notes"]]
    action_id, extra = _insert(ctx, args.track_id, notes, args.start_beat)
    out = {"action_id": action_id, "style": args.style,
           "about": grooves.GROOVES[args.style]["about"],
           "notes_inserted": len(notes), "bars": args.bars, "meter": overview.meter,
           "total_beats": args.bars * 4, "swing_percent": g["swing"],
           "lanes": g["lanes"], **extra}
    if args.phrasing and args.bars >= 4 and not grooves.GROOVES[args.style].get("build"):
        out["phrasing"] = ("bars vary over each 8: perc answers on even bars"
                           + (", turnaround in bar 4" if args.bars > 4 else "")
                           + (", fill in bar 8" if args.bars >= 8 else ""))
    return out


class BasslineArgs(BaseModel):
    track_id: str
    key: Optional[str] = Field(default=None,
                               description="Root of a named progression, e.g. 'A'")
    progression: Optional[str] = Field(
        default=None,
        description=f"One of: {', '.join(ChordProgression.COMMON_PROGRESSIONS.keys())}. "
                    "Or give chords instead")
    chords: Optional[str] = Field(
        default=None,
        description="Chord symbols as for insert_chords ('Am9 | Dm9 | Fmaj7 Em7'); "
                    "the line follows their roots (or slash bass) and chord tones")
    style: str = Field(default="pulse",
                       description="pulse | walking | syncopated | bounce | driving; with "
                                   "chords also: " + ", ".join(basslines.BASS_PATTERNS)
                                   + " (deep_house = rolling off-beat line with octave "
                                   "and fifth pickups that stays off the kick)")
    octave: int = Field(default=2, ge=0, le=4,
                        description="With chords: 1 = the sub register G1-F#2 a house bass "
                                    "lives in; 2 = an octave up")
    beats_per_chord: Optional[float] = Field(
        default=None, gt=0,
        description="Omitted: one bar of the session meter (4 in 4/4, 3 in 3/4 and 6/8)")
    repeat_to_bars: Optional[int] = Field(default=None, ge=1, le=256,
                                          description="With chords: loop to this many bars")
    start_beat: float = Field(default=0.0, ge=0)
    compensate_octave: bool = Field(
        default=True,
        description="Shift for basses known to sound an octave or two low (MDA "
                    "JX10/DX10 presets): written higher so they sound in the register asked")

    @model_validator(mode="after")
    def _source(self):
        if not self.chords and not (self.key and self.progression):
            raise ValueError("give chords, or key and progression")
        if not self.chords and self.style in basslines.BASS_PATTERNS \
                and self.style not in ("pulse", "walking", "syncopated", "bounce", "driving"):
            raise ValueError(f"style {self.style} needs chords (symbols)")
        return self


@registry.register("insert_bassline",
                   "Generate a bassline following a chord progression (a named one, "
                   "or chord symbols). Deep house / offbeat / rolling / octave / sub "
                   "styles lock to a four-on-the-floor kick. Undoable.",
                   BasslineArgs, mutates=True)
def insert_bassline(args, ctx):
    comp = sounds.compensation(ctx, args.track_id) if args.compensate_octave else {"semitones": 0}
    if args.chords:
        bpb = _bar_beats(ctx)
        prog = chord_theory.parse_progression(args.chords, bpb)
        if args.style in basslines.BASS_PATTERNS:
            events = basslines.bass_events(prog, style=args.style, octave=args.octave,
                                           beats_per_bar=bpb,
                                           repeat_to_bars=args.repeat_to_bars,
                                           transpose=comp["semitones"])
            notes = [MidiNote(pitch=e["pitch"], start_beat=e["start_beat"],
                              length_beats=e["length_beats"], velocity=e["velocity"])
                     for e in events]
            action_id, extra = _insert(ctx, args.track_id, notes, args.start_beat)
            out = {"action_id": action_id, "style": args.style,
                   "chords": [c.text for c, _, _ in prog],
                   "notes_inserted": len(notes),
                   "lowest_note": min(n.pitch for n in notes) - comp["semitones"],
                   **extra}
            glides = sum(1 for e in events if "glides_to" in e)
            if glides:
                out["glides"] = glides
                out["glide_note"] = (
                    f"{glides} note(s) overlap the next one to slide into it: the synth needs "
                    "legato with portamento (style guide role 808: Calf Monosynth set with "
                    "BASS_808), otherwise they play as separate notes")
            if comp.get("note"):
                out["octave_note"] = comp["note"]
            return out
        roots = [(c.bass if c.bass is not None else c.root, s, l) for c, s, l in prog]
    else:
        prog = ChordProgression.from_progression_name(args.progression,
                                                      _root_index(args.key))
        per = args.beats_per_chord or _bar_beats(ctx)
        roots = [(chord.root_note, i * per, per) for i, (chord, _d) in enumerate(prog.chords)]
    notes = []
    for root_pc, s, per_chord in roots:
        root_pitch = (args.octave + 1) * 12 + root_pc + comp["semitones"]
        beat = args.start_beat + s
        if args.style == "pulse":
            steps = [(i * 1.0, 0.9) for i in range(int(per_chord))]
        elif args.style == "walking":
            steps = [(i * 1.0, 1.0) for i in range(int(per_chord))]
        elif args.style == "syncopated":
            steps = [(0.0, 1.0), (1.5, 0.5), (2.5, 0.5), (3.0, 1.0)]
        elif args.style == "bounce":
            steps = [(0.0, 0.5), (0.5, 0.5), (2.0, 0.5), (2.5, 0.5)]
        elif args.style == "driving":
            steps = [(i * 0.5, 0.45) for i in range(int(per_chord * 2))]
        else:
            raise ValueError(f"unknown bass style {args.style!r}")
        for offset, length in steps:
            if offset < per_chord:
                notes.append(MidiNote(pitch=root_pitch, start_beat=beat + offset,
                                      length_beats=length, velocity=100))
    action_id, extra = _insert(ctx, args.track_id, notes)
    out = {"action_id": action_id, "notes_inserted": len(notes), **extra}
    if comp.get("note"):
        out["octave_note"] = comp["note"]
    return out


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
