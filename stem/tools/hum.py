"""Hum to track: a voice memo in, MIDI (and a whole track) in Ardour out.

* ``import_hum``     — transcribe a hummed / sung melody or a beatbox from a
  voice memo (m4a, caf, wav, mp3: ffmpeg reads it) and write it into the
  live session as a MIDI track: tempo and key detected (or given), notes
  quantized to the grid and snapped to the scale, beatbox hits sorted into
  kick / snare / hat.
* ``track_from_idea`` — the hum as the hook of a full arrangement in a
  style (afro_house): the log drum plays it, the chant sings it, a beatbox
  memo becomes the groove that opens the track (stem/ideas.py).
"""
from __future__ import annotations

import os
from typing import Literal, Optional

from pydantic import BaseModel, Field

from .core import registry
from ..ears import hum as H
from .. import ideas, dark


def _x(ctx):
    return lambda tool, **kw: registry.execute(tool, kw, ctx)


def _summary(a: dict) -> dict:
    out = {k: a.get(k) for k in ("file", "seconds", "mode", "voiced_share", "tempo")}
    if a.get("mode") == "melody":
        out["key"] = {"key": a["key"]["key"], "scale": a["key"]["scale"],
                      "confidence": (a["key"].get("detected") or {}).get("confidence"),
                      "given": a["key"].get("given")}
        out["notes"] = [{"beat": n["beat"], "length": n["length"], "pitch": n["pitch"],
                         "sung_midi": n["midi"]} for n in a["notes"]]
        out["snapped_to_scale"] = a.get("snapped")
    else:
        out["counts"] = a.get("counts")
        out["drums"] = [{"beat": d["beat"], "part": d["part"]} for d in a["drums"]]
    return out


class ImportHumArgs(BaseModel):
    path: str = Field(description="The voice memo: .m4a / .caf (iPhone), .wav, .mp3, anything ffmpeg reads")
    mode: Literal["auto", "melody", "beatbox", "vocal"] = Field(
        default="auto", description="auto: a memo that is mostly voiced is a melody, else a beatbox; "
                                    "vocal: a groove sung as syllables ('cha cha pon': chas on the shaker, "
                                    "pons on the djembe bass)")
    bpm: Optional[float] = Field(default=None, ge=40, le=240,
                                 description="The tempo you hummed at (default: detected)")
    grid: float = Field(default=0.25, gt=0, le=1, description="Quantize grid in beats (0.25 = 16ths)")
    key: Optional[str] = Field(default=None, description="Snap to this key's scale instead of the detected one, e.g. 'G'")
    scale: Optional[Literal["major", "minor"]] = None
    snap_to_key: bool = True
    track_name: Optional[str] = Field(default=None, description="Default 'Hum' (melody) or 'Beatbox'")
    start_beat: float = Field(default=0.0, ge=0, description="Where the first note lands")
    transpose: int = Field(default=0, ge=-36, le=36, description="Semitones, e.g. 12 to move a low hum up an octave")
    instrument_id: Optional[str] = None
    preset: Optional[str] = None
    set_session_tempo: bool = Field(default=False, description="Also set the session tempo to the hum's")


@registry.register(
    "import_hum",
    "Turn a voice memo into MIDI in the session: hum or sing a melody (or "
    "beatbox a groove) into your phone, give the file, and Stem detects the "
    "tempo and key (pYIN pitch tracking), cuts it into notes, quantizes them "
    "to the grid, snaps them to the scale (beatbox hits become kick / snare "
    "/ hat) and writes them on a new MIDI track. Undoable.",
    ImportHumArgs, mutates=True)
def import_hum(args, ctx):
    if not os.path.isfile(args.path):
        return {"error": f"no such file: {args.path}"}
    try:
        a = H.analyze(args.path, args.mode, args.bpm, args.grid, args.key, args.scale, args.snap_to_key)
    except Exception as e:
        return {"error": f"could not transcribe {args.path}: {e}"}
    if a.get("error"):
        return {"error": a["error"], **_summary(a)}
    X = _x(ctx)
    actions = []
    name = args.track_name or ("Hum" if a["mode"] == "melody" else "Beatbox")
    if args.set_session_tempo:
        r = X("set_tempo", bpm=round(a["tempo"]["bpm"], 2))
        if r.get("action_id"):
            actions.append(r["action_id"])
    kw = {"name": name}
    if args.instrument_id:
        kw.update(instrument_id=args.instrument_id, preset=args.preset)
    r = X("create_midi_track", **kw)
    if r.get("error"):
        return {"error": r["error"], **_summary(a)}
    tid = r.get("track_id", name)
    actions.append(r.get("action_id"))
    if a["mode"] == "melody":
        notes = [{"pitch": max(0, min(127, n["pitch"] + args.transpose)),
                  "start_beat": round(args.start_beat + n["beat"], 4), "length_beats": n["length"],
                  "velocity": n["velocity"]} for n in a["notes"]]
    else:
        notes = [{"pitch": d.get("pitch") if a["mode"] == "beatbox" else ideas.GROOVE_KIT[d["part"]],
                  "start_beat": round(args.start_beat + d["beat"], 4),
                  "length_beats": 0.25, "velocity": d["velocity"]} for d in a["drums"]]
    r = X("insert_midi_notes", track_id=tid, notes=notes)
    if r.get("error"):
        return {"error": r["error"], "action_id": actions[0], "action_ids": actions, **_summary(a)}
    actions.append(r.get("action_id"))
    actions = [x for x in actions if x]
    return {**_summary(a), "track_id": tid, "notes_written": len(notes),
            "action_id": actions[0], "action_ids": actions}


class ImportAudioClipArgs(BaseModel):
    path: str = Field(description="Any audio file ffmpeg reads (a voice memo, a recording)")
    start_s: float = Field(default=0.0, ge=0, description="Where the slice starts in the file")
    end_s: Optional[float] = Field(default=None, gt=0, description="Where it ends (default: the end)")
    source_bpm: Optional[float] = Field(default=None, ge=30, le=300,
                                        description="The tempo the clip was performed at; with it the clip is "
                                                    "time-stretched (pitch kept) to the session tempo")
    align_s: Optional[float] = Field(default=None, ge=0,
                                     description="The moment in the file that should land on `beat` "
                                                 "(e.g. the first hit); default start_s")
    beat: float = Field(default=0.0, ge=0, description="Where align_s lands in the session")
    target_lufs: float = Field(default=-18.0, ge=-40, le=-6, description="Loudness the slice is matched to")
    highpass_hz: float = Field(default=120.0, ge=0, le=1000)
    name: str = Field(default="Clip", min_length=1, max_length=40)


def _clip_audio(args, session_bpm):
    """(stereo float32 48 kHz, ratio, measured lufs) for the slice."""
    import subprocess
    import tempfile
    import numpy as np
    from ..ears import analysis as A
    ratio = (session_bpm / args.source_bpm) if args.source_bpm else 1.0
    af = []
    if args.highpass_hz > 0:
        af.append(f"highpass=f={args.highpass_hz:g}")
    r = ratio
    while r > 2.0:
        af.append("atempo=2.0"); r /= 2.0
    while r < 0.5:
        af.append("atempo=0.5"); r /= 0.5
    if abs(r - 1.0) > 1e-4:
        af.append(f"atempo={r:.6f}")
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "c.f32")
        cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{args.start_s:.4f}"]
        if args.end_s:
            cmd += ["-to", f"{args.end_s:.4f}"]
        cmd += ["-i", args.path]
        if af:
            cmd += ["-af", ",".join(af)]
        cmd += ["-ac", "2", "-ar", "48000", "-f", "f32le", out]
        subprocess.run(cmd, check=True, timeout=120, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        x = np.fromfile(out, dtype=np.float32).reshape(-1, 2).astype(np.float64)
    if x.size == 0:
        raise ValueError("the slice is empty")
    n = int(0.01 * 48000)
    if x.shape[0] > 2 * n:                                 # 10 ms fades, no clicks
        x[:n] *= np.linspace(0, 1, n)[:, None]
        x[-n:] *= np.linspace(1, 0, n)[:, None]
    lufs = A.integrated_lufs(x, 48000)
    if not np.isfinite(lufs):
        raise ValueError("the slice is silent")
    x = x * 10 ** ((args.target_lufs - lufs) / 20)
    pk = float(np.max(np.abs(x)))
    if pk > 0.89:                                         # keep a little headroom
        x = x * 0.89 / pk
    return x.astype(np.float32), ratio, A.integrated_lufs(x, 48000)


@registry.register(
    "import_audio_clip",
    "Bring a slice of any recording into the session as an audio track, "
    "locked to the grid: cut it (start_s..end_s), stretch it from the tempo "
    "it was performed at to the session's (pitch kept), match its loudness, "
    "high-pass it, and place it so a chosen moment (align_s, e.g. the first "
    "beatboxed hit) lands on a beat. For a voice memo under a track. Undoable.",
    ImportAudioClipArgs, mutates=True)
def import_audio_clip(args, ctx):
    from .arrange import _bridge_call
    from .vocoder import _render_path, _track_ids, _name_note, _write_replacing
    from ..voice import write_wav_stereo
    if not os.path.isfile(args.path):
        return {"error": f"no such file: {args.path}"}
    if args.end_s is not None and args.end_s <= args.start_s:
        return {"error": "end_s must be after start_s"}
    ov = ctx.bridge.get_session_overview()
    bpm = float(ov.tempo or 120.0)
    try:
        audio, ratio, lufs = _clip_audio(args, bpm)
    except Exception as e:
        return {"error": f"could not cut {args.path}: {e}"}
    align = args.align_s if args.align_s is not None else args.start_s
    lead = max(0.0, (align - args.start_s) / ratio)
    pos = args.beat * 60.0 / bpm - lead
    if pos < 0:
        return {"error": f"the clip would start before the session ({pos:.2f} s); "
                         "use a later beat or a later start_s"}
    slug, path = _render_path(args.name, "clip")
    _write_replacing(lambda p, a: write_wav_stereo(p, a, 48000), path, audio)
    before = set(_track_ids(ctx))
    result, err = _bridge_call(ctx.bridge.import_audio, "", path, pos)
    if err:
        return {"error": err, "file": path}
    new = [t for t in _track_ids(ctx) if t not in before]
    out = {"action_id": result, "track_id": new[0] if new else None, "file": path,
           "position_seconds": round(pos, 3), "stretch": round(ratio, 4),
           "seconds": round(audio.shape[0] / 48000, 2), "lufs": round(lufs, 1),
           "aligned": {"source_s": round(align, 3), "beat": args.beat}}
    note = _name_note(ctx, out["track_id"], slug)
    if note:
        out["name_note"] = note
    return out


class MemoChopsArgs(BaseModel):
    memo_path: str = Field(description="The voice memo whose syllables are chopped")
    notes: list = Field(min_length=1, description="[{beat, pitch (MIDI), beats}] the chops sing, in song beats")
    name: str = Field(default="Vocal Chops", min_length=1, max_length=40)
    target_lufs: float = Field(default=-17.0, ge=-40, le=-6)
    highpass_hz: float = Field(default=180.0, ge=0, le=1000)


@registry.register(
    "render_memo_chops",
    "Vocal chops from a real voice memo, tuned to a melody: each note gets "
    "one of the memo's syllables (long notes the low/vowel ones, short notes "
    "the bright ones) ringing at the note's pitch through a tuned resonator, "
    "a few ms wider on the right; written as one audio track from beat 0. "
    "Turns a beatboxed or whispered memo into a human vocal hook. Undoable.",
    MemoChopsArgs, mutates=True)
def render_memo_chops(args, ctx):
    import tempfile
    from ..ears import chops as CH
    from ..voice import write_wav_stereo
    if not os.path.isfile(args.memo_path):
        return {"error": f"no such file: {args.memo_path}"}
    try:
        notes = [{"beat": float(n["beat"]), "pitch": int(n["pitch"]), "beats": float(n["beats"])}
                 for n in args.notes]
    except (KeyError, TypeError, ValueError) as e:
        return {"error": f"notes need beat, pitch and beats: {e}"}
    bpm = float(ctx.bridge.get_session_overview().tempo or 120.0)
    try:
        y = H.load_audio(args.memo_path, CH.SR)
        hits = H.transcribe_vocal_perc(y, CH.SR)
    except Exception as e:
        return {"error": f"could not read {args.memo_path}: {e}"}
    if not hits:
        return {"error": "no syllables found in the memo"}
    audio, info = CH.render(y, hits, notes, bpm)
    d = tempfile.mkdtemp(prefix="stem_chops_")
    path = os.path.join(d, "chops.wav")
    write_wav_stereo(path, audio.astype("float32"), CH.SR)
    r = registry.execute("import_audio_clip", {"path": path, "start_s": 0.0, "align_s": 0.0, "beat": 0.0,
                                               "target_lufs": args.target_lufs, "highpass_hz": args.highpass_hz,
                                               "name": args.name}, ctx)
    if isinstance(r, dict) and r.get("error"):
        return r
    return {**r, **info, "memo_syllables": len(hits)}


class TrackFromIdeaArgs(BaseModel):
    hum_path: Optional[str] = Field(default=None, description="A voice memo of the hook, hummed or sung")
    groove_path: Optional[str] = Field(default=None, description=(
        "A voice memo of a groove sung as syllables ('cha cha cha pon pon pon'): the chas become "
        "the shaker, the pons the djembe bass and the log-drum hook, the chant sings your syllables "
        "back, and a slice of the memo itself opens the track"))
    groove_bpm: Optional[float] = Field(default=None, ge=40, le=240, description="The tempo you sang the groove at (default: detected)")
    use_memo_audio: bool = Field(default=True, description="Lay your own voice from the groove memo into the intro and breakdown")
    beatbox_path: Optional[str] = Field(default=None, description="Optional second memo: the groove, beatboxed")
    style: Literal["afro_house", "afro house"] = "afro_house"
    bpm: Optional[float] = Field(default=None, ge=60, le=200,
                                 description="The track's tempo (default: the style's, 121). The hook keeps its rhythm in beats")
    hum_bpm: Optional[float] = Field(default=None, ge=40, le=240, description="The tempo you hummed at (default: detected)")
    key: Optional[str] = None
    scale: Optional[Literal["major", "minor"]] = None
    grid: float = Field(default=0.25, gt=0, le=1)
    structure: Literal["groove", "hit"] = Field(default="groove", description=(
        "groove: the hypnotic, percussion-led afro house arrangement; hit: a song "
        "(your groove under a four-on-the-floor kick, at most 3 drum parts at once, a lead hook "
        "in call and answer on your rhythm, i-VI-III-VII chords on keys/stabs/pad, a melodic "
        "pumped bass, Stem singing a short phrase, intro-verse-build-drop at 0:40-break-"
        "build-final drop-outro, drops ~3 LU over the verse)"))
    phrase: Optional[str] = Field(default=None, max_length=40, description=(
        "structure=hit: the 1-3 word phrase Stem sings on the hook (default 'come a-live'; "
        "a hyphen splits a word into syllables)"))
    sound: Literal["auto", "surge", "stock"] = Field(default="auto", description=(
        "structure=hit: the instruments. surge: Surge XT factory patches picked by role "
        "(stem/surge.py) and Stem's synthesized Punch House Kit; stock: the MDA/Calf/Zyn "
        "instruments; auto: surge when its Stem presets are installed"))
    mood: Literal["bright", "dark", "deep"] = Field(default="bright", description=(
        "structure=hit: bright: the pop hit (pluck lead hook, i-VI-III-VII); dark: a deep / "
        "afro-tech house drop carried by the kick and a rolling saturated bass, dark minor 9th "
        "chords filtered and pumping, your memo's syllables on a 3-note minor hook, no lead "
        "(stem/dark.py; A minor at 123 bpm unless key/bpm are given; always minor); deep: the warm "
        "palette, fewer parts that flow: kick, clap, shaker, one round legato bass, one sustained "
        "pad with voice-led chords (Am9 Fmaj9 Dm9 Em11), one smooth hook; the memo never pitched, "
        "only itself, filtered and low (stem/deep.py; A minor at 122 bpm unless key/bpm are given)"))
    vocal: Literal["auto", "chops", "robot", "none"] = Field(default="auto", description=(
        "structure=hit: what sings the hook. chops: your memo's syllables tuned to it "
        "(render_memo_chops); robot: Stem's formant voice; none: the lead carries it; auto: "
        "chops when there is a memo"))


@registry.register(
    "track_from_idea",
    "Start from an idea in your head: hum the hook into a voice memo (and "
    "optionally beatbox the groove into another), or just sing a groove as "
    "syllables ('cha cha pon pon': groove_path; your chas play the shaker, "
    "your pons the djembe bass and the log-drum hook, the chant sings your "
    "syllables back and a slice of your own memo opens the track), and Stem builds a whole "
    "track around it in a style (afro_house, ~2:30): your hum becomes the "
    "log-drum hook and the melody the chant sings, in the key you hummed; "
    "your beatbox opens the track and rides under the groove; drums, rolling "
    "sub, pad, riser, buses, pump, master chain and section markers around "
    "it. One undo takes it all back (action_id).",
    TrackFromIdeaArgs, mutates=True)
def track_from_idea(args, ctx):
    if not args.hum_path and not args.groove_path:
        return {"error": "give hum_path (a hummed hook), groove_path (a sung groove), or both"}
    for p in (args.hum_path, args.beatbox_path, args.groove_path):
        if p and not os.path.isfile(p):
            return {"error": f"no such file: {p}"}
    if not args.hum_path:
        return _track_from_groove(args, ctx)
    try:
        a = H.analyze(args.hum_path, "melody", args.hum_bpm, args.grid, args.key, args.scale, True)
    except Exception as e:
        return {"error": f"could not transcribe {args.hum_path}: {e}"}
    if a.get("error"):
        return {"error": a["error"]}
    drums, b = None, None
    if args.beatbox_path:
        try:
            b = H.analyze(args.beatbox_path, "beatbox", args.hum_bpm, args.grid)
        except Exception as e:
            return {"error": f"could not transcribe {args.beatbox_path}: {e}"}
        if b.get("error"):
            return {"error": b["error"]}
        drums = b["drums"]
    k = a["key"]
    if not k.get("key"):
        return {"error": "could not tell the key of the hum; give key= and scale="}
    tonic = H.NAMES_SHARP.index(k["key"])
    bpm = args.bpm or 121.0
    log = []
    if args.structure == "hit" and args.mood == "deep":
        from ..deep import build_deep, DEEP_BPM
        t = tonic if k["scale"] == "minor" else (tonic + 9) % 12      # a major hum: its relative minor
        res = build_deep(_x(ctx), t, args.bpm or DEEP_BPM, log)
    elif args.structure == "hit" and args.mood == "dark":
        t = tonic if k["scale"] == "minor" else (tonic + 9) % 12      # a major hum: its relative minor
        res = dark.build_dark(_x(ctx), a["notes"], t, None, args.bpm or dark.DARK_BPM, log,
                              memo_path=args.hum_path if args.vocal != "none" else None)
    elif args.structure == "hit":
        vocal = args.vocal if args.vocal != "auto" else "chops"
        res = ideas.build_hit(_x(ctx), a["notes"], tonic, k["scale"], None, bpm, log,
                              phrase=args.phrase or ideas.HIT_PHRASE, sound=args.sound, vocal=vocal,
                              memo_path=args.hum_path)
    else:
        res = ideas.build_afro_house(_x(ctx), a["notes"], tonic, k["scale"], drums, bpm, log)
    if res.get("error"):
        return res
    out = {"hum": _summary(a), "beatbox": _summary(b) if b else None,
           "style": "afro_house", **{kk: vv for kk, vv in res.items() if kk != "first_action_id"}}
    if res.get("first_action_id"):
        out["action_id"] = res["first_action_id"]
        out["undo"] = {"available": True, "action_id": res["first_action_id"],
                       "note": "undo this action_id to take back the whole track"}
    return out


def _track_from_groove(args, ctx):
    """track_from_idea for a sung groove alone: no melody to take a key
    from, so the key is the one given (default F minor, the afro house
    track's) and the pons' pitches come from the memo (pYIN, when sung on a
    steady pitch) or from each pon's brightness."""
    try:
        g = H.analyze(args.groove_path, "vocal", args.groove_bpm, args.grid)
    except Exception as e:
        return {"error": f"could not transcribe {args.groove_path}: {e}"}
    if g.get("error"):
        return {"error": g["error"]}
    drums = g["drums"]
    if not any(d["part"] == "pon" for d in drums):
        return {"error": "the groove has no low hits ('pon', 'dum', 'boom') to build the hook from"}
    dark_mood = args.structure == "hit" and args.mood in ("dark", "deep")
    default_tonic = dark.DARK_KEY[0] if dark_mood else 5
    tonic = H.NAMES_SHARP.index(H._sharp(args.key)) if args.key else default_tonic
    scale = "minor" if dark_mood else (args.scale or "minor")
    motif = H.brightness_motif(drums, tonic, scale)
    hook = ideas.groove_hook(drums, motif)
    bpm = args.bpm or (dark.DARK_BPM if dark_mood else 121.0)
    if args.structure == "hit" and args.mood == "deep":
        from ..deep import DEEP_BPM
        bpm = args.bpm or DEEP_BPM
    clip = None
    if args.use_memo_audio:
        hits = g["hits"]
        clip = {"path": args.groove_path, "start_s": hits[0]["start"],
                "end_s": min(g["seconds"], hits[-1]["end"] + 0.25), "align_s": hits[0]["start"],
                "source_bpm": g["tempo"]["bpm"], "target_lufs": -17.0}
    log = []
    if args.structure == "hit" and args.mood == "deep":
        from ..deep import build_deep
        if clip:
            clip["target_lufs"] = -22.0      # a texture, low
        res = build_deep(_x(ctx), tonic, bpm=bpm, log=log,
                         memo_clip=clip if args.vocal != "none" else None)
    elif dark_mood:
        if clip:
            clip["target_lufs"] = -16.0
        res = dark.build_dark(_x(ctx), hook, tonic, groove=drums, bpm=bpm, log=log, memo_clip=clip,
                              memo_path=args.groove_path if args.vocal != "none" else None)
    elif args.structure == "hit":
        if clip:
            clip["target_lufs"] = -16.0
        vocal = args.vocal if args.vocal != "auto" else ("chops" if args.use_memo_audio else "robot")
        res = ideas.build_hit(_x(ctx), hook, tonic, scale, groove=drums, bpm=bpm, log=log, memo_clip=clip,
                              phrase=args.phrase or ideas.HIT_PHRASE, sound=args.sound, vocal=vocal,
                              memo_path=args.groove_path)
    else:
        res = ideas.build_afro_house(_x(ctx), hook, tonic, scale, None, bpm, log, groove=drums, memo_clip=clip)
    if res.get("error"):
        return res
    out = {"groove": {**_summary(g), "pitched_pons": g.get("pitched_pons"),
                      "motif": [H.NAMES_SHARP[p % 12] + str(p // 12 - 1) for p in motif],
                      "motif_from": "sung pitch" if g.get("pitched_pons") else "brightness of each pon"},
           "key": f"{H.NAMES_SHARP[tonic]} {scale}", "style": "afro_house", "structure": args.structure,
           **{kk: vv for kk, vv in res.items() if kk != "first_action_id"}}
    if res.get("first_action_id"):
        out["action_id"] = res["first_action_id"]
        out["undo"] = {"available": True, "action_id": res["first_action_id"],
                       "note": "undo this action_id to take back the whole track"}
    return out
