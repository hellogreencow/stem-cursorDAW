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
    if t == "insert_midi_notes" and tid in ("Drums", "Hats"):
        return caps["drums"]
    if t == "insert_midi_notes" and tid in ("Sub", "Bass", "Bass Grit"):
        return caps["bass"]
    if t == "insert_chords":
        return caps["chords"]
    if t == "render_memo_chops":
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
                    fallback: Optional[float] = None) -> dict:
    """The wall time of the video's first frame (``wall0``). Each view switch
    (after the first) is matched to the screen change nearest to `lag` seconds
    after it, within `tol`; wall0 is the median offset plus `settle`. With no
    match it is `fallback` (the recorder's own start time) and says so."""
    offs = []
    for s in list(switches)[1:]:
        near = [v for v in spikes if abs((s - t_start) - v - lag) < tol]
        if near:
            offs.append(s - min(near, key=lambda v: abs((s - t_start) - v - lag)))
    if offs:
        return {"wall0": float(statistics.median(offs)) + settle, "matched": len(offs),
                "spread": float(max(offs) - min(offs)), "source": "view switches"}
    if fallback is None:
        raise ValueError("no view switch matched a screen change, and no recorder start time to fall back on")
    return {"wall0": float(fallback), "matched": 0, "spread": None, "source": "recorder start"}


# ------------------------------------------------------------- cut list

def cut_segments(marks: dict, build_s: float = 22.0, mix_s: float = 7.5, finish_s: float = 4.5) -> list:
    """(wall from, wall to, output seconds): the build, auto_mix, the finish."""
    tfi, am1, done = marks["tfi"], marks["am1"], marks["done"]
    segs = [(marks["first_track"] - 1.0, tfi + 1.0, build_s), (tfi + 1.0, am1, mix_s), (am1, done + 1.0, finish_s)]
    for a, b, n in segs:
        if b <= a or n <= 0:
            raise ValueError(f"empty cut segment {a:.2f}-{b:.2f} -> {n} s")
    return segs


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
                 caps: dict = DEFAULT_CAPTIONS) -> str:
    """The whole subtitle file for the cut."""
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
    sp = speeds(segs)
    o1, o2 = intro + segs[0][2], intro + segs[0][2] + segs[1][2]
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
    """`out_s` seconds of output from `src` at `ss`, played `speed` times fast."""
    vf = f"setpts=(PTS-STARTPTS)/{speed},fps={fps},scale={width}:{height}:flags=lanczos,format=yuv420p"
    return ["ffmpeg", "-v", "error", "-y", "-ss", f"{ss:.3f}", "-i", src, "-t", f"{out_s * speed:.3f}", "-vf", vf,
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
             lens: Sequence[float] = (22.0, 7.5, 4.5)) -> dict:
    """Every segment command of the cut, in order, plus the timeline."""
    marks = trace_marks(trace)
    segs = cut_segments(marks, *lens)
    cmds, parts = [], []

    def seg(i, src, ss, n, speed=1.0):
        p = os.path.join(workdir, f"vseg{i}.mp4")
        cmds.append(segment_cmd(src, ss, n, p, speed))
        parts.append(p)
    seg(0, rec, 0.5, intro)                       # the empty session, under the memo title
    for i, (a, b, n) in enumerate(segs):
        seg(i + 1, rec, a - wall0, n, speed=(b - a) / n)
    seg(len(segs) + 1, play, play_offset, tail)
    build_end = intro + sum(n for _, _, n in segs)
    return {"segments": segs, "commands": cmds, "parts": parts, "intro": intro,
            "build_end": build_end, "end": build_end + tail, "marks": marks}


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
