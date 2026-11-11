"""Build video: "watch Stem build a song in Ardour", the pure parts.

The recording (scripts/record_build.py) runs scripts/memo_to_track.py against a
stock Ardour on an X display, grabs the screen with ffmpeg x11grab, and writes a
per-call trace (one JSON line per Stem tool call: begin / call with wall time,
seconds, args). This module turns the trace and the two recordings (the build,
then a short playback of the drop) into the captioned 720p cut:

* :func:`stage_labels` names each call's stage ("kick + clap", "the rolling
  bass + sub", "Stem listens: auto_mix ...");
* :func:`view_switches` and :func:`estimate_offset` line the trace up with the
  video (the driver's editor <-> mixer switches are full-frame changes);
* :func:`cut_segments` / :func:`out_time` are the cut list: the build sped up,
  auto_mix much faster, the finish, then the drop with sound;
* :func:`captions_ass` writes the ASS subtitle file;
* the ``*_cmd`` functions build every ffmpeg command line.

Ported from the 2026-11-08 run that made stem_dark_build.mp4 (NOTES.md,
"Build video"). Nothing here touches Ardour, the display or ffmpeg itself.
"""
from __future__ import annotations

import json
import os
import re
import statistics
from typing import Callable, Iterable, Optional, Sequence

#: tools the driver shows on Ardour's mixer window (the rest on the editor)
MIX_TOOLS = frozenset({
    "create_bus", "add_send", "add_effect", "set_plugin_parameter", "route_to_bus",
    "add_compressor", "add_master_chain", "add_drive", "add_eq", "add_sidechain_pump",
    "set_track_gain", "add_clipper"})
#: tools that change nothing on screen: no camera move for them
NO_VIEW_TOOLS = frozenset({"get_style_guide", "get_session_overview", "listen", "auto_mix"})

#: the stage captions. Defaults are the dark build's (stem/dark.py); a JSON file
#: passed to ``record_build.py cut --captions`` overrides any of them.
DEFAULT_CAPTIONS = {
    "setup": "tracks · Surge XT patches · Deep Dark Kit",
    "drums": "kick tuned to A + clap on 2 & 4",
    "bass": "the rolling bass + sub",
    "chords": "Am9 – Dm9, voiced low",
    "hook": "your memo, chopped into a 3-note hook",
    "memo": "your memo in the intro",
    "builds": "builds: riser, snare roll, filters",
    "mix": "saturation · sidechain pump · space",
    "master": "master chain",
    "listen": "Stem listens: auto_mix vs house reference drops",
    "punch": "punch: reese off the sub's octave, sub -4 dB",
    "loudness": "loudness: drops to target LUFS, peaks under -1 dBTP",
    "export": "save · Ardour export · 256k mp3",
    "title": "Oli's voice memo",
    "subtitle": "“cha cha cha cha pon pon pon” · 8 s · iPhone",
    "drop": "the drop",
    "status_build": "stock Ardour 9.8 · live",
    "status_mix": "auto_mix renders + measures",
    "status_finish": "punch · loudness · export",
}

#: (2026-11-11) the warm deep build's captions (stem/deep.py, --mood deep).
#: ``{Bass}``, ``{Chords}``, ``{Hook}``: the preset the trace's
#: create_midi_track call loaded on that track (:func:`fill_presets`), so a
#: caption names the patch the run actually used.
DEEP_CAPTIONS = dict(DEFAULT_CAPTIONS, **{
    "setup": "tracks · Surge XT patches · Stem Deep Round Kit",
    "drums": "untuned kick + clap · 16th shaker",
    "bass": "one round sub bass, legato: {Bass}",
    "chords": "one warm pad, Am9 – Fmaj9 – Dm9 – Em11: {Chords}",
    "hook": "one slow hook: {Hook}",
    "memo": "your memo as itself, filtered, low",
    "mix": "space · sidechain pump · warm EQ",
    "loudness": "loudness: intro, verse, breakdown, drops to target",
    "status_finish": "loudness · export",
})

#: captions by memo_to_track --mood (bright has no set of its own yet: the dark one)
MOOD_CAPTIONS = {"dark": DEFAULT_CAPTIONS, "deep": DEEP_CAPTIONS}


def trace_mood(trace: Sequence[dict]) -> Optional[str]:
    """memo_to_track's --mood from the trace's start line (None: not given)."""
    args = list(next((e for e in trace if e.get("kind") == "start"), {}).get("args") or [])
    for i, x in enumerate(args):
        if x == "--mood" and i + 1 < len(args):
            return args[i + 1]
        if x.startswith("--mood="):
            return x.split("=", 1)[1]
    return None


def trace_bpm(trace: Sequence[dict]) -> Optional[float]:
    """The tempo the build set (its first set_tempo call), None without one.
    The deep build is 122 bpm, the dark one 123: the drop's time comes from
    here, not from a default (2026-11-11: a 123 default put the deep song's
    playback 0.65 s late)."""
    e = next((e for e in trace if e.get("kind") == "call" and e.get("tool") == "set_tempo"), None)
    bpm = ((e or {}).get("args") or {}).get("bpm")
    return float(bpm) if bpm else None


def track_presets(trace: Sequence[dict]) -> dict:
    """{track name: preset short name} from the create_midi_track calls."""
    out = {}
    for e in trace:
        if e.get("kind") == "call" and e.get("tool") == "create_midi_track":
            a = e.get("args") or {}
            if a.get("name") and a.get("preset"):
                # "Basses/Sub 3", or a Stem role preset "Stem warm_bass: Sub 3" -> "Sub 3"
                out[a["name"]] = str(a["preset"]).rsplit("/", 1)[-1].rsplit(": ", 1)[-1]
    return out


def fill_presets(caps: dict, trace: Sequence[dict]) -> dict:
    """Captions with ``{Track}`` replaced by that track's preset; a caption
    naming a track the run had no preset for loses its ``: {Track}`` tail."""
    pre = track_presets(trace)
    out = {}
    for k, v in caps.items():
        for name in re.findall(r"\{(\w[\w ]*)\}", v):
            v = v.replace("{%s}" % name, pre[name]) if name in pre else re.sub(r":? *\{%s\}" % re.escape(name), "", v)
        out[k] = v
    return out


def captions_for(trace: Sequence[dict], overrides: Optional[dict] = None) -> dict:
    """The caption set for this run: by its --mood, the run's presets filled
    in, then any overrides."""
    caps = dict(MOOD_CAPTIONS.get(trace_mood(trace) or "", DEFAULT_CAPTIONS))
    caps.update(overrides or {})
    return fill_presets(caps, trace)


#: arguments worth showing on a call's panel line
PANEL_ARGS = ("name", "track_id", "preset", "style", "bpm", "reference", "chords", "kind", "amount")


# --------------------------------------------------------------------- trace

def read_trace(path: str) -> list:
    with open(path) as f:
        return [json.loads(l) for l in f if l.strip()]


def trace_marks(trace: Sequence[dict]) -> dict:
    """The wall times the cut is built on: start, done, the end of
    track_from_idea, the first created track and auto_mix's span."""
    calls = [e for e in trace if e.get("kind") == "call"]

    def first(pred, default=None):
        return next((e for e in calls if pred(e)), default)
    start = next(e["t"] for e in trace if e.get("kind") == "start")
    done = next(e["t"] for e in trace if e.get("kind") == "done")
    tfi = first(lambda e: e["tool"] == "track_from_idea")
    if tfi is None:
        raise ValueError("the trace has no track_from_idea call: not a memo_to_track run")
    ft = first(lambda e: e["tool"] == "create_midi_track")
    am = first(lambda e: e["tool"] == "auto_mix")
    return {"start": start, "done": done, "tfi": tfi["t"],
            "first_track": ft["t"] if ft else start,
            "am0": (am["t"] - am.get("secs", 0)) if am else tfi["t"],
            "am1": am["t"] if am else tfi["t"] + 2.0, "auto_mix": am is not None}


def stage(e: dict, caps: dict = DEFAULT_CAPTIONS) -> Optional[str]:
    """The build stage of one call made inside track_from_idea."""
    t, a = e["tool"], e.get("args") or {}
    tid = str(a.get("track_id") or a.get("name") or "")
    if t in ("set_tempo", "create_midi_track", "list_instruments", "get_style_guide"):
        return caps["setup"]
    if t == "insert_midi_notes" and tid in ("Drums", "Hats", "Shaker"):
        return caps["drums"]
    if t == "insert_midi_notes" and tid in ("Sub", "Bass", "Bass Grit"):
        return caps["bass"]
    if t == "insert_chords" or (t == "insert_midi_notes" and tid in ("Chords", "Pad")):
        return caps["chords"]
    if t == "render_memo_chops" or (t == "insert_midi_notes" and tid == "Hook"):
        return caps["hook"]
    if t == "import_audio_clip":
        return caps["memo"]
    if t in ("add_riser", "add_filter_sweep") or (t == "insert_midi_notes" and "Riser" in tid):
        return caps["builds"]
    if t in ("add_send", "create_bus", "add_drive", "add_sidechain_pump", "add_reverb_bus",
             "set_plugin_parameter", "add_compressor", "add_eq", "set_track_gain"):
        return caps["mix"]
    if t == "add_master_chain" or (t == "write_automation" and tid == "Master"):
        return caps["master"]
    return None


def stage_labels(trace: Sequence[dict], caps: dict = DEFAULT_CAPTIONS) -> list:
    """(wall begin, wall end, label or None, call) per call except
    track_from_idea itself. Calls after track_from_idea are the script's own
    steps: auto_mix, the punch EQ, loudness automation, save/export."""
    m = trace_marks(trace)
    out = []
    for e in trace:
        if e.get("kind") != "call" or e["tool"] == "track_from_idea":
            continue
        after = e["t"] > m["tfi"]
        s = caps["listen"] if e["tool"] == "auto_mix" else None
        if after and e.get("top") and e["tool"] == "add_eq":
            s = caps["punch"]
        if after and e.get("top") and e["tool"] in ("set_plugin_parameter", "write_automation"):
            s = caps["loudness"]
        if after and e.get("top") and e["tool"] == "save_session":
            s = caps["export"]
        s = s or (stage(e, caps) if e["t"] <= m["tfi"] + 0.5 else None)
        out.append((e["t"] - e.get("secs", 0), e["t"], s, e))
    return out


# ----------------------------------------------------------------- sync

def view_switches(trace: Sequence[dict]) -> list:
    """Wall times the driver switched between Ardour's editor and mixer."""
    view, sw = None, []
    for e in trace:
        if e.get("kind") != "begin":
            continue
        t = e["tool"]
        if t in MIX_TOOLS and view != "mixer":
            view = "mixer"
            sw.append(e["t"])
        elif t not in MIX_TOOLS and t not in NO_VIEW_TOOLS and view != "editor":
            view = "editor"
            sw.append(e["t"])
    return sw


def frame_spikes(diffs: Iterable[float], fps: float, threshold: float = 15.0) -> list:
    """Video times of full-frame changes from per-frame mean abs differences
    (diffs[i] is frame i+1 vs frame i)."""
    return [(i + 1) / fps for i, v in enumerate(diffs) if v > threshold]


def estimate_offset(switches: Sequence[float], spikes: Sequence[float], t_start: float,
                    lag: float = 2.0, tol: float = 2.5, settle: float = 0.15,
                    fallback: Optional[float] = None, match_tol: float = 0.6, window: float = 30.0) -> dict:
    """The wall time of the video's first frame (``wall0``). Each view switch
    (after the first) is a full-frame change in the video a moment later; the
    offset ``switch - spike`` that the most switches agree on (within
    `match_tol`) wins, searched within `window` s of the prior (the recorder's
    own start time, `fallback`, when given; else ``t_start + lag``), and wall0
    is the median of the agreeing offsets plus `settle`. With fewer than two
    agreeing it is `fallback` and says so.

    2026-11-11, the first live run of record_build: the old rule matched each
    switch to the spike nearest ``t_start + lag`` within `tol` (2.5 s), which
    assumed the video starts about when the driver does. Live the driver's
    start mark came 4.2 s after the recorder (its imports), the true offset
    was 0.2-0.6 s from the recorder's start for all 10 switches, and the old
    rule matched 2 of them by accident (spread 2.49 s): wall0 5.6 s late.
    `tol` is kept for callers; it no longer gates a match."""
    sw = list(switches)[1:]
    prior = float(fallback) if fallback is not None else t_start + lag
    best = []
    for c in sorted({s - v for s in sw for v in spikes if abs(s - v - prior) <= window}):
        offs = []
        for s in sw:
            near = [v for v in spikes if abs(s - v - c) <= match_tol]
            if near:
                offs.append(s - min(near, key=lambda v: abs(s - v - c)))
        if len(offs) > len(best) or (len(offs) == len(best) and offs and
                                     abs(statistics.median(offs) - prior) < abs(statistics.median(best) - prior)):
            best = offs
    if len(best) >= 2:
        return {"wall0": float(statistics.median(best)) + settle, "matched": len(best),
                "of": len(sw), "spread": float(max(best) - min(best)), "source": "view switches"}
    if fallback is None:
        raise ValueError("no view switch matched a screen change, and no recorder start time to fall back on")
    return {"wall0": float(fallback), "matched": len(best), "of": len(sw), "spread": None, "source": "recorder start"}


def clamp_segments(segs: Sequence[tuple], wall0: float, rec_seconds: Optional[float], margin: float = 0.25) -> tuple:
    """The cut segments kept inside the recording: a segment running past
    the video's last frame ends there instead (it plays a little faster; its
    output length stays, so the drop's sound still lands on the drop).
    Returns (segments, seconds cut off the last one)."""
    if not rec_seconds:
        return list(segs), 0.0
    last = wall0 + rec_seconds - margin
    out, lost = [], 0.0
    for a, b, n in segs:
        if b > last:
            lost = max(lost, b - max(a, last))
            b = last
        if b <= a:
            raise ValueError(f"the recording ends ({rec_seconds:.1f} s) before the cut segment at {a - wall0:.1f} s")
        out.append((a, b, n))
    return out, lost


# ------------------------------------------------------------- cut list

def cut_segments(marks: dict, build_s: float = 22.0, mix_s: float = 7.5, finish_s: float = 4.5) -> list:
    """(wall from, wall to, output seconds): the build, auto_mix, the finish."""
    tfi, am1, done = marks["tfi"], marks["am1"], marks["done"]
    segs = [(marks["first_track"] - 1.0, tfi + 1.0, build_s), (tfi + 1.0, am1, mix_s), (am1, done + 1.0, finish_s)]
    for a, b, n in segs:
        if b <= a or n <= 0:
            raise ValueError(f"empty cut segment {a:.2f}-{b:.2f} -> {n} s")
    return segs


def build_spans(labels: Sequence[tuple], a: float, b: float) -> list:
    """The build segment [a, b] cut at its stage changes: (wall from, wall
    to, label). A call's stage starts at its end (as its caption does), an
    unlabelled call keeps the stage before it, equal neighbours join."""
    cps = []
    for _, e_end, s, e in sorted(labels, key=lambda r: r[1]):
        if s is None or not (a < e_end < b) or e["tool"] == "auto_mix":
            continue
        if not cps or cps[-1][1] != s:
            cps.append((e_end, s))
    spans, t0, cur = [], a, None
    for t, s in cps:
        if t > t0:
            spans.append((t0, t, cur))
        t0, cur = t, s
    spans.append((t0, b, cur))
    out = []
    for x in spans:
        if out and (out[-1][2] == x[2] or x[2] is None):
            out[-1] = (out[-1][0], x[1], out[-1][2])
        else:
            out.append(x)
    return out


def warp_segment(seg: tuple, spans: Sequence[tuple], min_out: float = 1.4, min_speed: float = 0.7,
                 fps: int = 24) -> list:
    """(2026-11-11) The build segment as pieces, one per stage span, each
    played at its own speed so a short stage still holds its caption: every
    labelled span gets at least `min_out` s of output (no slower than
    `min_speed`), the rest share what is left by wall time. Outputs are whole
    frames and sum to the segment's. The first live run of the deep build
    wrote the bass, the pad and the hook in about 1 s each: at the build's
    2.6x their captions lasted 0.4 s and merge_stages folded all three into
    the drums' caption."""
    a, b, n = seg
    spans = [x for x in spans if x[1] > x[0]] or [(a, b, None)]
    W = sum(y - x for x, y, _ in spans)
    fixed = {}
    for _ in range(len(spans) + 1):
        free = [i for i in range(len(spans)) if i not in fixed]
        budget = n - sum(fixed.values())
        Wf = sum(spans[i][1] - spans[i][0] for i in free) or 1.0
        changed = False
        for i in free:
            x, y, s = spans[i]
            share = budget * (y - x) / Wf
            if s is not None and share < min_out:
                fixed[i] = max(share, min(min_out, (y - x) / min_speed))
                changed = True
        if not changed:
            break
    budget = n - sum(fixed.values())
    free = [i for i in range(len(spans)) if i not in fixed]
    Wf = sum(spans[i][1] - spans[i][0] for i in free)
    outs = [fixed[i] if i in fixed else (budget * (spans[i][1] - spans[i][0]) / Wf if Wf else 0.0)
            for i in range(len(spans))]
    if not free or budget <= 0:                     # all short: plain wall-time shares
        outs = [n * (y - x) / W for x, y, _ in spans]
    frames = [max(1, int(round(o * fps))) for o in outs]
    frames[frames.index(max(frames))] += int(round(n * fps)) - sum(frames)
    return [(x, y, f / fps) for (x, y, _), f in zip(spans, frames)]


def out_time(wall: float, segs: Sequence[tuple], intro: float) -> Optional[float]:
    """Where a wall time lands in the cut (None: outside the build)."""
    o = intro
    for a, b, n in segs:
        if wall < a:
            return None
        if wall <= b:
            return o + (wall - a) * n / (b - a)
        o += n
    return None


def speeds(segs: Sequence[tuple]) -> list:
    return [(b - a) / n for a, b, n in segs]


# --------------------------------------------------------------- captions

ASS_HEAD = [
    "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1280", "PlayResY: 720", "WrapStyle: 2", "",
    "[V4+ Styles]",
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
    "Style: Panel,DejaVu Sans,19,&H00FFFFFF,&H00FFFFFF,&H00000000,&H28000000,0,0,0,0,100,100,0,0,3,10,0,1,20,20,18,1",
    "Style: Status,DejaVu Sans,22,&H0000E5FF,&H00FFFFFF,&H00000000,&H28000000,1,0,0,0,100,100,0,0,3,10,0,9,20,20,18,1",
    "Style: Title,DejaVu Sans,28,&H00FFFFFF,&H00FFFFFF,&H00000000,&H10000000,1,0,0,0,100,100,0,0,3,24,0,5,60,60,40,1",
    "Style: Big,DejaVu Sans,30,&H00FFFFFF,&H00FFFFFF,&H00000000,&H20000000,1,0,0,0,100,100,0,0,3,14,0,8,40,40,30,1",
    "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]


def ts(x: float) -> str:
    """ASS time: h:mm:ss.cc."""
    x = max(0.0, x)
    h, m, s = int(x // 3600), int(x % 3600 // 60), x % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def dialogue(a: float, b: float, style: str, text: str) -> str:
    return f"Dialogue: 0,{ts(a)},{ts(b)},{style},,0,0,0,,{text}"


def merge_stages(spans: Sequence[tuple], min_s: float = 0.7) -> list:
    """No flicker: consecutive equal labels join, and a stage caption shorter
    than `min_s` gives its time to the one before it."""
    keep = []
    for a, b, t in spans:
        if keep and (b - a < min_s or keep[-1][2] == t):
            keep[-1] = (keep[-1][0], b, keep[-1][2])
            continue
        keep.append((a, b, t))
    return keep


def caption_timeline(labels: Sequence[tuple], segs: Sequence[tuple], intro: float) -> list:
    """Stage captions on the output timeline: (from, to, label). auto_mix is
    placed at its start (it runs long), every other call at its end."""
    build_end = intro + sum(n for _, _, n in segs)
    spans, cur, c0 = [], None, intro
    for a, b, s, e in sorted(labels, key=lambda r: r[0] if r[3]["tool"] == "auto_mix" else r[1]):
        o = out_time(a if e["tool"] == "auto_mix" else b, segs, intro)
        if o is None or s is None:
            continue
        if s != cur:
            if cur:
                spans.append((c0, o, cur))
            cur, c0 = s, o
    if cur:
        spans.append((c0, build_end - 0.3, cur))
    # ASS times are centiseconds: round as the file will, then merge
    rounded = [(round(a, 2), round(b, 2), t) for a, b, t in spans]
    return merge_stages(rounded)


def panel_text(e: dict) -> str:
    args = e.get("args") or {}
    keep = {k: v for k, v in args.items() if k in PANEL_ARGS}
    return e["tool"] + "(" + ", ".join(f"{k}={v}" for k, v in keep.items()) + ")"


def command_caption(args: Sequence[str]) -> str:
    """The memo_to_track command as a viewer reads it: paths as basenames,
    the chroot-only flags left out."""
    out, skip = [], False
    for x in args:
        if skip:
            skip = False
            continue
        if x in ("--render-dir", "--host-prefix", "--clip"):
            skip = True
            continue
        out.append(os.path.basename(x) if os.sep in x else x)
    return "python scripts/memo_to_track.py " + " ".join(out)


def captions_ass(trace: Sequence[dict], segs: Sequence[tuple], intro: float, tail: float,
                 drop_label: str, out_name: str, command: Optional[str] = None,
                 caps: dict = DEFAULT_CAPTIONS, groups: Optional[Sequence[tuple]] = None) -> str:
    """The whole subtitle file for the cut. `segs` are the video's pieces
    (wall -> output); `groups` the three parts the status line names (build,
    auto_mix, finish), the pieces themselves when not given."""
    labels = stage_labels(trace, caps)
    build_end = intro + sum(n for _, _, n in segs)
    end = build_end + tail
    lines = list(ASS_HEAD)
    lines.append(dialogue(0, intro, "Title", "{\\fs44}" + caps["title"] + "{\\fs26\\b0}\\N" + caps["subtitle"]))
    for a, b, t in caption_timeline(labels, segs, intro):
        lines.append(dialogue(a, b, "Big", t))
    if command is None:
        start = next((e for e in trace if e.get("kind") == "start"), {})
        command = command_caption(start.get("args") or [])
    lines.append(dialogue(intro, intro + 3.5, "Panel", "{\\fs17}" + command))
    for a, b, s, e in labels:
        o = out_time(b, segs, intro)
        if o is None or o < intro + 3.5:
            continue
        lines.append(dialogue(o, min(o + 0.45, build_end), "Panel", panel_text(e)))
    g = list(groups) if groups is not None else list(segs)
    sp = speeds(g)
    o1, o2 = intro + g[0][2], intro + g[0][2] + g[1][2]
    lines.append(dialogue(intro, o1, "Status", caps["status_build"] + " · ×%.1f" % sp[0]))
    lines.append(dialogue(o1, o2, "Status", caps["status_mix"] + " · ×%.0f" % sp[1]))
    lines.append(dialogue(o2, build_end, "Status", caps["status_finish"] + " · ×%.0f" % sp[2]))
    lines.append(dialogue(build_end, end, "Big", drop_label))
    lines.append(dialogue(build_end, end, "Status", out_name))
    return "\n".join(lines) + "\n"


def mmss(seconds: float) -> str:
    return f"{int(seconds // 60)}:{int(round(seconds % 60)):02d}"


# ---------------------------------------------------------- ffmpeg commands

def x11grab_cmd(display: str, out: str, seconds: float, fps: int = 6, size: str = "1920x1080") -> list:
    """Record the X display for `seconds` (ffmpeg's own -t, so the file is
    finalized: a SIGINT through sudo once lost the last ~15 s)."""
    return ["ffmpeg", "-loglevel", "error", "-y", "-f", "x11grab", "-framerate", str(fps), "-video_size", size,
            "-i", display, "-t", str(seconds), "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-pix_fmt", "yuv420p", out]


def in_root(cmd: Sequence[str], chroot: Optional[str] = None, userspec: str = "1000:1000",
            timeout_s: Optional[float] = None) -> list:
    """A command as run on the box: inside `chroot` as `userspec` when given,
    under ``timeout -k 5`` when a timeout is given."""
    cmd = list(cmd)
    if timeout_s is not None:
        cmd = ["timeout", "-k", "5", str(int(timeout_s))] + cmd
    if chroot:
        cmd = ["sudo", "chroot", f"--userspec={userspec}", chroot] + cmd
    return cmd


def normalize_cmd(src: str, dst: str) -> list:
    """Re-encode a raw recording with a keyframe every 6 frames (fast seeks)."""
    return ["ffmpeg", "-v", "error", "-y", "-i", src, "-vf", "setpts=PTS-STARTPTS", "-c:v", "libx264",
            "-preset", "veryfast", "-crf", "20", "-g", "6", "-an", dst]


def segment_cmd(src: str, ss: float, out_s: float, dst: str, speed: float = 1.0,
                width: int = 1280, height: int = 720, fps: int = 24) -> list:
    """`out_s` seconds of output from `src` at `ss`, played `speed` times fast.

    The input is read for ``out_s * speed`` s (``-t`` before ``-i``) and the
    output stops at whole frames of `out_s` (``-frames:v``). 2026-11-11, the
    first live run: ``-t out_s * speed`` sat after ``-i``, an OUTPUT limit, so
    a piece sped up 2.6x ran 2.6x too long (until the recording ran out), the
    pieces summed to 89.8 s and the final ``-t 50`` hid it: the drop's sound
    played over build footage. The Nov 8 cut_video.py had the same line."""
    vf = f"setpts=(PTS-STARTPTS)/{speed},fps={fps},scale={width}:{height}:flags=lanczos,format=yuv420p"
    return ["ffmpeg", "-v", "error", "-y", "-ss", f"{ss:.3f}", "-t", f"{out_s * speed + 1.0 / fps:.3f}", "-i", src,
            "-vf", vf, "-frames:v", str(max(1, int(round(out_s * fps)))),
            "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", dst]


def concat_cmd(list_file: str, dst: str) -> list:
    return ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", list_file, "-c", "copy", dst]


def concat_list(paths: Sequence[str]) -> str:
    return "".join(f"file '{p}'\n" for p in paths)


def audio_graph(intro: float, build_end: float, drop_s: float, pre: float = 2.0, post: float = 10.0) -> str:
    """The soundtrack: the memo under the title (faded), silence over the
    build, the song from `pre` s before the drop."""
    return (f"[1:a]atrim=0:{intro},afade=t=out:st={intro - 0.6}:d=0.6,aresample=48000,aformat=channel_layouts=stereo[m];"
            f"[2:a]atrim={drop_s - pre}:{drop_s + post},asetpts=PTS-STARTPTS,afade=t=in:d=0.15,aresample=48000,aformat=channel_layouts=stereo[s];"
            f"anullsrc=r=48000:cl=stereo,atrim=0:{build_end - intro}[z];[m][z][s]concat=n=3:v=0:a=1[a]")


def ass_filter_path(path: str) -> str:
    """The ass= filter's argument, with colons, backslashes and quotes escaped."""
    return path.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def final_cmd(video: str, memo: str, song: str, ass: str, out: str, intro: float, build_end: float,
              end: float, drop_s: float) -> list:
    return ["ffmpeg", "-v", "error", "-y", "-i", video, "-i", memo, "-i", song,
            "-filter_complex", audio_graph(intro, build_end, drop_s), "-map", "0:v", "-map", "[a]",
            "-vf", f"ass={ass_filter_path(ass)}", "-c:v", "libx264", "-preset", "medium", "-crf", "22",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
            "-t", f"{end:.2f}", out]


def cut_plan(trace: Sequence[dict], rec: str, play: str, play_offset: float, wall0: float,
             workdir: str, intro: float = 4.0, tail: float = 12.0,
             lens: Sequence[float] = (22.0, 7.5, 4.5), rec_seconds: Optional[float] = None,
             caps: dict = DEFAULT_CAPTIONS, warp: bool = True) -> dict:
    """Every segment command of the cut, in order, plus the timeline."""
    marks = trace_marks(trace)
    segs, lost = clamp_segments(cut_segments(marks, *lens), wall0, rec_seconds)
    cmds, parts = [], []

    def seg(i, src, ss, n, speed=1.0):
        p = os.path.join(workdir, f"vseg{i}.mp4")
        cmds.append(segment_cmd(src, ss, n, p, speed))
        parts.append(p)
    pieces = list(segs)
    if warp:
        pieces = warp_segment(segs[0], build_spans(stage_labels(trace, caps), segs[0][0], segs[0][1])) + list(segs[1:])
    seg(0, rec, 0.5, intro)                       # the empty session, under the memo title
    for i, (a, b, n) in enumerate(pieces):
        seg(i + 1, rec, a - wall0, n, speed=(b - a) / n)
    seg(len(pieces) + 1, play, play_offset, tail)
    build_end = intro + sum(n for _, _, n in segs)
    return {"segments": segs, "pieces": pieces, "commands": cmds, "parts": parts, "intro": intro,
            "build_end": build_end, "end": build_end + tail, "marks": marks, "lost_s": round(lost, 2)}


# ------------------------------------------------------- headless Ardour

def seed_files(major: int = 9) -> dict:
    """Files (relative to Ardour's config dir) that let a fresh headless
    Ardour start with no dialog: first-run wizard skipped, no memory-locking
    warning, the Dummy engine autostarted, and a real-level (no normalize)
    export preset."""
    return {
        f".a{major}": "",
        "instant.xml": '<?xml version="1.0" encoding="UTF-8"?>\n<instant>\n  <no-memory-warning/>\n</instant>\n',
        "config": (
            '<?xml version="1.0" encoding="UTF-8"?>\n<Ardour>\n  <Config>\n'
            '    <Option name="hide-dummy-backend" value="0"/>\n'
            '    <Option name="try-autostart-engine" value="1"/>\n  </Config>\n  <Extra>\n'
            '    <AudioMIDISetup>\n      <EngineStates>\n'
            '        <State backend="None (Dummy)" driver="Normal Speed" device="Silence" input-device="" '
            'output-device="" sample-rate="48000" buffer-size="1024" n-periods="0" input-latency="0" '
            'output-latency="0" lm-input="" lm-output="" active="1" use-buffered-io="0" '
            'midi-option="1 in, 1 out, Silence" lru="1792765081">\n          <MIDIDevices/>\n        </State>\n'
            '      </EngineStates>\n    </AudioMIDISetup>\n  </Extra>\n</Ardour>\n'),
        "export/stem_real_level.preset": (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<ExportPreset id="c0ffee00-5157-4e00-8a1d-000000000032" name="Stem real level">\n'
            '  <ExportFormat id="20b4ab09-6452-4cb3-bd66-b921cdbd2942"/>\n  <ExportFilename>\n'
            '    <Folder relative="1" path="export"/>\n    <Field name="label" enabled="0"/>\n'
            '    <Field name="session" enabled="0"/>\n    <Field name="snapshot" enabled="0"/>\n'
            '    <Field name="timespan" enabled="1"/>\n    <Field name="revision" enabled="0"/>\n'
            '    <Field name="time" enabled="0" value="T_None"/>\n    <Field name="date" enabled="0" value="D_None"/>\n'
            '  </ExportFilename>\n</ExportPreset>\n'),
    }


def run_ardour_sh() -> str:
    """The launcher run inside the box: Xvfb on the display, then Ardour."""
    return ("#!/bin/bash\n# usage: run_ardour.sh <home> <display number> <ardour args...>\n"
            "home=$1; disp=$2; shift 2\n"
            "export HOME=$home DISPLAY=:$disp NO_AT_BRIDGE=1\n"
            "Xvfb :$disp -screen 0 1920x1080x24 -nolisten tcp > $HOME/xvfb.log 2>&1 &\n"
            "sleep 2\n"
            "exec ${ARDOUR:-/usr/bin/ardour} \"$@\" > $HOME/ardour.log 2>&1\n")


def is_popup(name: str) -> bool:
    """A window the recording hides: anything but Ardour's own editor/mixer
    (instrument plugin GUIs open on track creation even with
    open_gui_after_adding_plugin off)."""
    return bool(name) and not name.startswith(("Editor:", "Mixer:")) and "Ardour" not in name and name != "Recorder"
