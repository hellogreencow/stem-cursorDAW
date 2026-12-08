"""A real vocoder robot lead: a synth that "talks".

``render_robot_voice`` renders a robot voice from words with Stem's own
formant synthesizer (stem/voice.py: no recording, nothing copyrighted),
timed to a lead's notes or a rhythm, and imports it as an audio track.
``add_vocoder`` puts Calf Vocoder on a carrier synth track and feeds the
voice track into its side-chain (modulator) input, so the synth plays the
notes and the voice shapes them into words. The voice track is then heard
only through the vocoder.

The usual chat move ("give the drop a Daft Punk style robot vocal"):
create_midi_track for the carrier (style guide role vocoder_carrier, set
with VOCODER_CARRIER), write the melody, render_robot_voice(text,
follow_track=carrier), then add_vocoder(track_id=carrier,
modulator_id=<the voice track>).
"""
import os
import re
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, model_validator

from .. import voice
from .arrange import _bridge_call
from .core import registry
from .mixing import _set, _undo_all

#: Calf Vocoder's "Bands" is an index: 0..4 -> 8, 12, 16, 24, 32 bands (its GUI pages)
BANDS = {8: 0, 12: 1, 16: 2, 24: 3, 32: 4}

#: per character: band count, filter steepness ("Isolation" 2..9), the band
#: followers' attack/release in ms, and "Out", the vocoder's output gain.
#: More bands and fast followers = clearer words; fewer, slower bands = the
#: smeared talkbox/choir colour. Measured live (8.12 and 9.8, 2026-10-22,
#: Calf Monosynth carrier with VOCODER_CARRIER, Stem's robot voice): with
#: Out at 1.0 the vocoder ran 8 dB over the dry carrier with peaks at
#: +7 dBFS, so each character's Out brings it back to about the carrier's
#: level (robot: RMS within 1 dB of the dry carrier, peaks near -2 dBFS).
CHARACTERS = {
    "robot":   {"bands": 24, "Isolation": 6.0, "Attack": 3.0, "Release": 35.0, "High-Q": 1.0,
                "Out": 0.35},
    "talkbox": {"bands": 16, "Isolation": 4.0, "Attack": 6.0, "Release": 60.0, "High-Q": 0.0,
                "Out": 0.6},
    "choir":   {"bands": 12, "Isolation": 3.0, "Attack": 25.0, "Release": 180.0, "High-Q": 0.0,
                "Out": 0.6},
}

#: Above this median pitch (E4) the carrier's harmonics are too far apart
#: for the vowels' first formant (270-730 Hz): measured live, the same
#: phrase an octave lower (A3-E4 instead of A4-E5) followed the voice's
#: vowels clearly better (spectral match 0.45 vs 0.28) and its syllables
#: came out more even (12 dB spread vs 20).
HIGH_CARRIER = 64


def voice_dir() -> str:
    return os.environ.get("STEM_VOICE_DIR") or os.path.expanduser("~/.stem/voices")


def _track_ids(ctx) -> list:
    return [t.track_id for t in ctx.bridge.get_session_overview().tracks]


def _render_path(name: str, fallback: str):
    """(slug, path) of the WAV a voice render is written to: always
    <voice dir>/<slug>.wav. Ardour names the imported track after the file,
    so the file must carry the requested name. Ardour's import copies the
    audio into the session (verified live 2026-11-01, 9.8), so this file is
    only the hand-off: rewriting it never touches a track already imported.
    It used to pick "<slug> 2.wav" when a file was already there (say,
    left by an earlier failed run), and the track came in as "Chop 2"."""
    slug = re.sub(r"[^A-Za-z0-9 _-]+", "", name).strip() or fallback
    return slug, os.path.join(voice_dir(), f"{slug}.wav")


def _write_replacing(writer, path: str, audio) -> None:
    """Write next to path, then rename over it: an existing file of that
    name is replaced whole, and a failed write leaves no half file there."""
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, f".{os.path.basename(path)}.{os.getpid()}.tmp")
    try:
        writer(tmp, audio)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _name_note(ctx, track_id, slug):
    """A plain note when the new track did not get the requested name
    (Ardour renames an import whose name a track in the session already
    has)."""
    if not track_id:
        return None
    try:
        names = {t.track_id: t.name for t in ctx.bridge.get_session_overview().tracks}
    except Exception:
        return None
    got = names.get(track_id) or track_id
    if got == slug:
        return None
    return (f"a track named '{slug}' is already in the session, so Ardour named this "
            f"one '{got}'; give a different name to choose it")


class RenderRobotVoice(BaseModel):
    text: str = Field(min_length=1, max_length=400,
                      description="Words to say, spelled as they sound; a hyphen splits "
                                  "syllables ('feel the mu-sic', 'bo-dy'). One syllable "
                                  "per note or per rhythm step")
    follow_track: Optional[str] = Field(
        default=None, description="Time one syllable to each note onset of this track "
                                  "(the vocoder's carrier/lead) from start_beat on")
    start_beat: float = Field(default=0.0, ge=0)
    end_beat: Optional[float] = Field(default=None, gt=0,
                                      description="With follow_track: only notes before this beat")
    rhythm: Optional[List[float]] = Field(
        default=None, description="Without follow_track: beats per syllable, cycled "
                                  "(default one beat each)")
    name: str = Field(default="Robot Voice", description="Name of the imported audio track")

    @model_validator(mode="after")
    def _check(self):
        if self.rhythm is not None and (not self.rhythm or any(r <= 0 for r in self.rhythm)):
            raise ValueError("rhythm needs positive beat lengths")
        if self.end_beat is not None and self.end_beat <= self.start_beat:
            raise ValueError("end_beat must be after start_beat")
        if not voice.split_syllables(self.text):
            raise ValueError("text has no letters to say")
        return self


@registry.register(
    "render_robot_voice",
    "Render a robot voice saying the given words (Stem's own formant synth: no "
    "recording, nothing copyrighted) timed to a lead's notes (follow_track) or a "
    "rhythm, and import it as an audio track. It is the modulator for "
    "add_vocoder: on its own it is a dry buzzy voice. Undoable.",
    RenderRobotVoice, mutates=True)
def render_robot_voice(args, ctx):
    syls = voice.split_syllables(args.text)
    ov = ctx.bridge.get_session_overview()
    tempo = float(ov.tempo or 120.0)
    notes = None
    if args.follow_track:
        try:
            all_notes = ctx.bridge.get_midi_notes(args.follow_track)
        except Exception as e:
            return {"error": f"cannot read the notes of {args.follow_track}: {e}"}
        onsets = {}
        for n in all_notes:
            if n.start_beat < args.start_beat - 1e-6:
                continue
            if args.end_beat is not None and n.start_beat >= args.end_beat - 1e-6:
                continue
            k = round(n.start_beat, 4)
            onsets[k] = max(onsets.get(k, 0.0), n.length_beats)
        if not onsets:
            return {"error": f"{args.follow_track} has no notes from beat {args.start_beat:g}"
                             + (f" to {args.end_beat:g}" if args.end_beat else "")}
        notes = sorted(onsets.items())
    plan = voice.plan_syllables(syls, args.start_beat, rhythm=args.rhythm, notes=notes)
    first = plan[0][1]
    spb = 60.0 / tempo
    audio = voice.render_voice([p[0] for p in plan],
                               [(p[1] - first) * spb for p in plan],
                               [p[2] * spb for p in plan])
    # Ardour names the imported track after the file, so keep the name readable
    slug, path = _render_path(args.name, "voice")
    _write_replacing(voice.write_wav, path, audio)
    before = set(_track_ids(ctx))
    result, err = _bridge_call(ctx.bridge.import_audio, "", path, first * spb)
    if err:
        return {"error": err, "file": path}
    new = [t for t in _track_ids(ctx) if t not in before]
    out = {"action_id": result, "track_id": new[0] if new else None, "file": path,
           "starts_at_beat": first, "seconds": round(len(audio) / voice.SR, 2),
           "syllables": [{"text": s, "beat": round(b, 3), "beats": round(l, 3)}
                         for s, b, l in plan]}
    name_note = _name_note(ctx, out["track_id"], slug)
    if name_note:
        out["name_note"] = name_note
    if args.follow_track:
        used = min(len(syls), len(plan))
        if len(syls) > len(plan):
            out["note"] = (f"{len(syls) - len(plan)} syllable(s) left over: "
                           f"{args.follow_track} has only {len(plan)} notes there")
        elif len(plan) > len(syls):
            out["note"] = (f"{len(plan) - used} note(s) reuse the last syllable "
                           f"'{syls[-1]}'")
    out["next"] = ("add_vocoder(track_id=<carrier synth track>, modulator_id="
                   f"{out['track_id']!r}) makes the synth say it")
    return out


class AddVocoder(BaseModel):
    track_id: str = Field(description="The carrier: a synth track playing the melody "
                                      "(bright and sustained, e.g. role vocoder_carrier)")
    modulator_id: str = Field(description="The track whose sound shapes the carrier: "
                                          "usually the render_robot_voice track")
    character: Literal["robot", "talkbox", "choir"] = Field(
        default="robot", description="robot: 24 sharp bands, fast (clear words); talkbox: "
                                     "16 bands, rounder; choir: 12 slow bands, smeared")
    bands: Optional[Literal[8, 12, 16, 24, 32]] = Field(default=None,
                                                        description="Override the band count")
    carrier_blend: float = Field(default=0.0, ge=0, le=1,
                                 description="Some dry carrier under the vocoder (0 = none)")


@registry.register(
    "add_vocoder",
    "Make a synth talk: put a vocoder (Calf Vocoder) on the carrier track and "
    "feed the modulator track (a voice, e.g. from render_robot_voice) into its "
    "side-chain input. The synth's notes give the pitch, the voice gives the "
    "words. The modulator is then heard only through the vocoder. One undo "
    "removes it and puts the modulator's routing back.",
    AddVocoder, mutates=True)
def add_vocoder(args, ctx):
    result, err = _bridge_call(ctx.bridge.add_vocoder, args.track_id, args.modulator_id)
    if err:
        return {"error": err}
    if result.get("already_wired") or result.get("repaired"):
        # The carrier already has this vocoder (asked twice, or after the
        # session was reopened): its settings are left as they are, and only
        # broken wiring is put back (one undo). A second vocoder in series
        # would take the voice off the first and silence the lead.
        out = {k: v for k, v in result.items() if v is not None and k != "ok"}
        out["actions"] = [result["action_id"]] if result.get("action_id") else []
        if result.get("already_wired"):
            out["noop"] = True
            out["note"] = (f"{args.track_id} already speaks with {args.modulator_id}'s words "
                           "through its vocoder; nothing changed. Change its sound with "
                           "set_plugin_parameter")
        else:
            out["note"] = (f"{args.track_id}'s vocoder was there but its wiring was broken; "
                           "repaired (" + "; ".join(result["repaired"]) + "). Its settings "
                           "were left as they were. One undo puts the old wiring back")
        return out
    actions = [result["action_id"]]
    idx = (result.get("plugin") or {}).get("index")
    ch = dict(CHARACTERS[args.character])
    bands = args.bands or ch.pop("bands")
    ch.pop("bands", None)
    values = {"Bands": float(BANDS[bands]), **ch}
    if args.carrier_blend:
        values["Carrier"] = round(args.carrier_blend * 0.5, 3)
    applied = {}
    try:
        _set(ctx, args.track_id, idx, values, actions, applied)
    except Exception as e:
        _undo_all(ctx, actions)
        return {"error": f"vocoder settings failed ({e}); undone"}
    out = {k: v for k, v in result.items() if v is not None and k not in ("ok", "action_id")}
    try:
        pitches = sorted(n.pitch for n in ctx.bridge.get_midi_notes(args.track_id))
    except Exception:
        pitches = []
    if pitches and pitches[len(pitches) // 2] > HIGH_CARRIER:
        out["warning"] = ("the carrier melody sits high (median note "
                          f"{pitches[len(pitches) // 2]}); words come out clearer an octave "
                          "lower, around A3-E4 (transpose -12)")
    out.update({"action_id": actions[0], "actions": actions, "character": args.character,
                "bands": bands, "settings": applied,
                "note": (f"{args.track_id} now speaks with {args.modulator_id}'s words; "
                         f"{args.modulator_id} is no longer heard on its own (it feeds "
                         "only the vocoder). Words land where both play: carrier notes "
                         "and syllables need to overlap")})
    return out


class ChopNote(BaseModel):
    beat: float = Field(ge=0)
    beats: float = Field(gt=0, le=16)
    pitch: float = Field(ge=36, le=96, description="MIDI note (60 = C4); fractions allowed")
    bend: Optional[float] = Field(default=None, ge=-12, le=12,
                                  description="Semitones over the note's tail: negative falls")


class RenderVocalChop(BaseModel):
    text: str = Field(min_length=1, max_length=400,
                      description="Syllables to sing, spelled as they sound, one per note, "
                                  "cycled ('oh ay ya oh', 'hey'); a hyphen splits a word")
    follow_track: Optional[str] = Field(
        default=None, description="Sing the melody of this MIDI track (its top note at each "
                                  "onset, its rhythm) from start_beat on: the chop doubles "
                                  "the lead")
    notes: Optional[List[ChopNote]] = Field(default=None,
                                            description="Or the melody itself: beat, beats, "
                                                        "pitch, optional bend")
    start_beat: float = Field(default=0.0, ge=0)
    end_beat: Optional[float] = Field(default=None, gt=0)
    transpose: int = Field(default=0, ge=-24, le=24,
                           description="Semitones; 12 sings the lead an octave up")
    voice: Literal["female", "male", "child"] = "female"
    layers: int = Field(default=2, ge=1, le=6,
                        description="1 dry centre voice; 2 a wide double (the chop lead); "
                                    "3-6 a stack of voices (a shout, a crowd 'hey')")
    scoop: float = Field(default=1.5, ge=0, le=7,
                         description="Semitones each note scoops up from")
    fall: float = Field(default=-2.0, ge=-12, le=0,
                        description="Semitones a note falls when a rest follows it")
    gate: float = Field(default=0.85, gt=0.1, le=1.0,
                        description="Share of each note sung: lower is choppier")
    breath: float = Field(default=0.06, ge=0, le=0.4)
    tone: Literal["soft", "buzz"] = Field(
        default="soft",
        description="soft: a gentler voice (6 dB/oct harmonics, spread phases, breath "
                    "and air above 5 kHz), less buzzy; buzz: the original harsher "
                    "formant buzz")
    name: str = Field(default="Vocal Chop", description="Name of the imported audio track")

    @model_validator(mode="after")
    def _check(self):
        if bool(self.follow_track) == bool(self.notes):
            raise ValueError("give follow_track or notes (one of them)")
        if not voice.split_syllables(self.text):
            raise ValueError("text has no letters to sing")
        if self.end_beat is not None and self.end_beat <= self.start_beat:
            raise ValueError("end_beat must be after start_beat")
        return self


def _top_line(notes, start, end):
    """(start, length, pitch) of the highest note at each onset."""
    top = {}
    for n in notes:
        if n.start_beat < start - 1e-6 or (end is not None and n.start_beat >= end - 1e-6):
            continue
        k = round(n.start_beat, 4)
        if k not in top or n.pitch > top[k][1]:
            top[k] = (n.length_beats, n.pitch)
    return [(s, l, p) for s, (l, p) in sorted(top.items())]


@registry.register(
    "render_vocal_chop",
    "Sing a hook as a pitched vocal chop (the chopped vocal lead of moombahton and "
    "Major Lazer / Jack U style drops, or a 'hey!' shout): Stem's own formant voice "
    "sings short syllables on a melody (a lead track's notes, or notes given), "
    "scooping into each note and falling at phrase ends, doubled into a wide "
    "stereo pair, and imports it as an audio track. No samples, nothing "
    "copyrighted. Undoable.",
    RenderVocalChop, mutates=True)
def render_vocal_chop(args, ctx):
    syls = voice.split_syllables(args.text)
    ov = ctx.bridge.get_session_overview()
    tempo = float(ov.tempo or 120.0)
    spb = 60.0 / tempo
    if args.follow_track:
        try:
            src = ctx.bridge.get_midi_notes(args.follow_track)
        except Exception as e:
            return {"error": f"cannot read the notes of {args.follow_track}: {e}"}
        line = _top_line(src, args.start_beat, args.end_beat)
        if not line:
            return {"error": f"{args.follow_track} has no notes from beat {args.start_beat:g}"
                             + (f" to {args.end_beat:g}" if args.end_beat else "")}
        bends = None
    else:
        line = sorted((n.beat, n.beats, n.pitch) for n in args.notes)
        order = sorted(range(len(args.notes)), key=lambda i: args.notes[i].beat)
        bends = {j: args.notes[i].bend for j, i in enumerate(order)
                 if args.notes[i].bend is not None}
    line = [(s, l, p + args.transpose) for s, l, p in line]
    low = [p for _, _, p in line if p < 45 or p > 88]
    plan = voice.plan_chop(syls, line, gate=args.gate, fall=args.fall, bends=bends)
    first = plan[0]["beat"]
    events = [{"syllable": e["syllable"], "start_s": (e["beat"] - first) * spb,
               "seconds": e["beats"] * spb, "pitch": e["pitch"], "bend": e["bend"]}
              for e in plan]
    audio = voice.render_vocal_chop(events, voice=args.voice, layers=args.layers,
                                    scoop=args.scoop, breath=args.breath, tone=args.tone)
    slug, path = _render_path(args.name, "chop")
    _write_replacing(voice.write_wav_stereo, path, audio)
    before = set(_track_ids(ctx))
    result, err = _bridge_call(ctx.bridge.import_audio, "", path, first * spb)
    if err:
        return {"error": err, "file": path}
    new = [t for t in _track_ids(ctx) if t not in before]
    out = {"action_id": result, "track_id": new[0] if new else None, "file": path,
           "starts_at_beat": first, "seconds": round(len(audio) / voice.SR, 2),
           "stereo": args.layers > 1, "voice": args.voice, "layers": args.layers,
           "tone": args.tone,
           "notes_sung": len(plan),
           "falls": sum(1 for e in plan if e["bend"] < 0),
           "syllables": [{"text": e["syllable"], "beat": round(e["beat"], 3),
                          "pitch": round(e["pitch"], 2)} for e in plan[:32]]}
    name_note = _name_note(ctx, out["track_id"], slug)
    if name_note:
        out["name_note"] = name_note
    if len(plan) > 32:
        out["syllables_shown"] = 32
    if low:
        out["warning"] = (f"{len(low)} note(s) sit outside a singing range (A2-E6); "
                          "transpose by 12 so the chop sounds like a voice")
    out["next"] = ("high-pass it around 180 Hz and add_effect reverb or delay for space; "
                   "route it to the Music bus with the lead")
    return out
