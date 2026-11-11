#!/usr/bin/env python
"""Record "watch Stem build a song in Ardour": a screen recording of stock
Ardour while scripts/memo_to_track.py builds a song from a voice memo, cut
into a captioned 720p video that ends on the drop with sound.

Three steps (NOTES.md, "Build video"):

    # 1. record: launch Ardour headless on Xvfb, grab the screen, run the build
    python scripts/record_build.py record --workdir /tmp/bv --root /srv/c9 \
        --home /home/user/ardtest/h9 --session /home/user/ardtest/sess/dark_rec \
        -- MEMO.m4a /tmp/bv/song.mp3 --structure hit --mood dark --auto-mix \
           --reference house_drop --render-dir /home/user/ardtest/exp --host-prefix /srv/c9

    # 2. cut: captions from the per-call trace, the build sped up, the drop
    python scripts/record_build.py cut --workdir /tmp/bv --memo MEMO.m4a \
        --song /tmp/bv/song.mp3 --out /tmp/bv/stem_build.mp4

`--root` is a chroot holding Ardour (leave it out when Ardour is on this
machine); `--home` and `--session` are paths as Ardour sees them. The Ardour
home must already have Stem's loader registered (LIVE_ARDOUR.md, "Bridge
loading"); `record` seeds the rest (no first-run wizard, Dummy engine,
real-level export preset) and installs the bridge with the recording's eval
side channel (scripts/record_build_eval.lua), which the camera work uses.
`drive` and `play` are the steps `record` runs as Ardour's user.
"""
import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)

from stem import buildvideo as BV  # noqa: E402

#: where stock Ardour 9.8's startup dialogs put their buttons at 1920x1080
#: (x, y, seconds to wait after); harmless when no dialog is up
DEFAULT_CLICKS = "808,328,1.5;792,372,2;1021,666,14;1188,736,3"


def host_path(root, p):
    """A path inside the box as this machine sees it."""
    return os.path.join(root, p.lstrip("/")) if root else p


#: the build recorder's own command line, anchored: `timeout -k 5 N ffmpeg ...`
#: carries the same words, and a SIGINT to both reaches ffmpeg twice (timeout
#: forwards it), which is ffmpeg's "Immediate exit requested": no trailer and
#: the encoder's buffered frames gone. 2026-11-11, the first live run: the
#: build video ended 2.5 s before the build did, ~5 s short of the stop.
RECORDER_PATTERN = "^ffmpe[g] -loglevel error -y -f x11grab"


def stop_recorder_cmd(root):
    """SIGINT to the x11grab ffmpeg alone (not its timeout wrapper)."""
    return (["sudo"] if root else []) + ["pkill", "-INT", "-f", RECORDER_PATTERN]


def video_seconds(path):
    """A video's duration by ffprobe (None when unreadable)."""
    r = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path], timeout=60)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


def song_bpm(given, trace, default=123.0):
    """--bpm when given, else the tempo the traced build set, else 123."""
    return float(given) if given else (BV.trace_bpm(trace) or default)


def parse_clicks(s):
    out = []
    for part in filter(None, (s or "").split(";")):
        x, y, w = part.split(",")
        out.append((int(x), int(y), float(w)))
    return out


def _run(cmd, timeout=60, **kw):
    """A short foreground command (never a background one: those get Popen
    with their output to a file)."""
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw)


def _bg(cmd, log_path):
    log = open(log_path, "w")
    return subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)


def _sudo_write(path, text, root):
    """Write a file in the box (through sudo when the box is a chroot)."""
    if not root:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").write(text)
        return
    _run(["sudo", "mkdir", "-p", os.path.dirname(path)])
    p = subprocess.run(["sudo", "tee", path], input=text, text=True, stdout=subprocess.DEVNULL, timeout=30)
    if p.returncode:
        raise RuntimeError(f"could not write {path}")


def xdo_cmd(root, display, *args):
    """xdotool on the box's display (as root inside a chroot, as on 2026-11-08)."""
    pre = ["sudo", "chroot", root] if root else []
    return pre + ["env", f"DISPLAY=:{display}", "xdotool", *args]


def xdo(a, *args):
    return _run(xdo_cmd(a.root, a.display, *args), timeout=20).stdout


# ------------------------------------------------------------------ seed

def seed(a):
    """Startup-dialog-free config + run_ardour.sh + the bridge (repo impl
    behind the eval wrapper) in the Ardour home."""
    home = host_path(a.root, a.home)
    cfg = os.path.join(home, ".config", f"ardour{a.major}")
    for rel, text in BV.seed_files(a.major).items():
        _sudo_write(os.path.join(cfg, rel), text, a.root)
    _sudo_write(os.path.join(home, "run_ardour.sh"), BV.run_ardour_sh(), a.root)
    stem = os.path.join(home, ".stem")
    _sudo_write(os.path.join(stem, "repo_bridge_impl.lua"),
                open(os.path.join(REPO, "stem", "bridge", "bridge_impl.lua")).read(), a.root)
    _sudo_write(os.path.join(stem, "bridge_impl.lua"), open(os.path.join(HERE, "record_build_eval.lua")).read(), a.root)
    _sudo_write(os.path.join(stem, "reload"), "1\n", a.root)
    for f in ("eval.lua", "eval.out"):
        _run((["sudo"] if a.root else []) + ["rm", "-f", os.path.join(stem, f)])
    if a.root:
        _run(["sudo", "chmod", "+x", os.path.join(home, "run_ardour.sh")])
        _run(["sudo", "chown", "-R", a.userspec, home])
    else:
        os.chmod(os.path.join(home, "run_ardour.sh"), 0o755)
    loader = os.path.join(cfg, "ui_scripts")
    return {"home": home, "loader_registered": os.path.exists(loader) and "Stem Agent Bridge" in open(loader).read()}


# --------------------------------------------------------- ardour process

def kill_ardour(a):
    pre = ["sudo"] if a.root else []
    # bracketed patterns: pkill must not match the shell running it
    _run(pre + ["pkill", "-f", f"ardou[r]-{a.major}"])
    _run(pre + ["pkill", "-f", f"Xvf[b] :{a.display}"])
    time.sleep(1)


def launch(a):
    kill_ardour(a)
    sess = host_path(a.root, a.session)
    pre = ["sudo"] if a.root else []
    _run(pre + ["rm", "-rf", sess])
    _run(pre + ["mkdir", "-p", os.path.dirname(sess)])
    if a.root:
        _run(["sudo", "chown", a.userspec, os.path.dirname(sess)])
    cmd = BV.in_root([os.path.join(a.home, "run_ardour.sh"), a.home, str(a.display), "-N", a.session],
                     a.root, a.userspec, timeout_s=a.max_minutes * 60 + 600)
    _bg(cmd, os.path.join(a.workdir, "ardour.log"))
    time.sleep(12)
    for x, y, w in parse_clicks(a.clicks):
        xdo(a, "mousemove", str(x), str(y), "click", "1")
        time.sleep(w)


def as_ardour_user(a, sub, *args, memo_args=None):
    """This script run again as Ardour's user (HOME at its home): the
    `drive`, `ping` and `play` steps. memo_to_track's arguments go last,
    after --."""
    pre = ["sudo", "-u", "#" + a.userspec.split(":")[0]] if a.root else []
    cmd = pre + ["env", f"HOME={host_path(a.root, a.home)}", "STEM_NO_BRIDGE_INSTALL=1",
                 a.python, os.path.abspath(__file__), sub, "--display", str(a.display)]
    cmd += (["--root", a.root] if a.root else []) + list(args)
    if memo_args is not None:
        cmd += ["--", *memo_args]
    return cmd


def wait_bridge(a, tries=24):
    for i in range(tries):
        r = _run(as_ardour_user(a, "ping"), timeout=40)
        if "BRIDGE_UP" in r.stdout:
            return True
        if i in (2, 6):          # the engine dialog's Start, when it shows
            xdo(a, "mousemove", "1166", "715", "click", "1")
        if i % 5 == 4:
            _sudo_write(os.path.join(host_path(a.root, a.home), ".stem", "reload"), "1\n", a.root)
        time.sleep(5)
    return False


def fill_screen(a):
    ids = xdo(a, "search", "--onlyvisible", "--name", "Ardour").split()
    for i in ids:
        xdo(a, "windowmove", i, "0", "0")
        xdo(a, "windowsize", i, "1920", "1080")
    return ids


def recorder(a, name, seconds, fps):
    """x11grab in the box, writing <box>/<home>/<name>.ts; returns (proc, host path)."""
    inside = os.path.join(a.home, name + ".ts")
    cmd = BV.in_root(BV.x11grab_cmd(f":{a.display}", inside, seconds, fps), a.root, a.userspec, timeout_s=seconds + 10)
    return _bg(cmd, os.path.join(a.workdir, f"rec_{name}.log")), host_path(a.root, inside)


def record(a):
    os.makedirs(a.workdir, exist_ok=True)
    trace = os.path.join(a.workdir, "trace.jsonl")
    plan = {"seed": "config, run_ardour.sh, bridge", "launch": a.session,
            "record": BV.x11grab_cmd(f":{a.display}", os.path.join(a.home, "rec_build.ts"), a.max_minutes * 60, a.fps),
            "drive": as_ardour_user(a, "drive", "--trace", trace, memo_args=a.memo_args),
            "play": as_ardour_user(a, "play", "--at", "<drop - 2 s>")}
    if a.dry_run:
        print(json.dumps(plan, indent=1))
        return 0
    if not a.memo_args:
        raise SystemExit("record: give memo_to_track's arguments after --")
    print(json.dumps(seed(a)), flush=True)
    launch(a)
    if not wait_bridge(a):
        kill_ardour(a)
        raise SystemExit("Ardour came up without Stem's bridge answering (see ardour.log; is the loader registered?)")
    fill_screen(a)
    time.sleep(3)
    rp, rec_path = recorder(a, "rec_build", a.max_minutes * 60, a.fps)
    rec_started = time.time()
    time.sleep(2)
    log = os.path.join(a.workdir, "drive.log")
    with open(log, "w") as lf:
        rc = subprocess.run(as_ardour_user(a, "drive", "--trace", trace, memo_args=a.memo_args), stdout=lf,
                            stderr=subprocess.STDOUT, timeout=a.max_minutes * 60).returncode
    time.sleep(3)
    _run(stop_recorder_cmd(a.root))
    try:
        rp.wait(timeout=30)
    except subprocess.TimeoutExpired:
        rp.kill()
    meta = {"rec": rec_path, "rec_started": rec_started, "drive_rc": rc, "trace": trace}
    if rc == 0:
        at = a.drop_beat * 60.0 / song_bpm(a.bpm, BV.read_trace(trace)) - 2.0
        pp, play_path = recorder(a, "rec_play", a.tail + 2, 12)
        time.sleep(0.6)
        _run(as_ardour_user(a, "play", "--at", f"{at:.3f}", "--seconds", str(a.tail + 1)), timeout=120)
        pp.wait(timeout=a.tail + 40)
        meta.update(play=play_path, play_offset=0.6, play_at=at)
    json.dump(meta, open(os.path.join(a.workdir, "meta.json"), "w"), indent=1)
    if not a.keep_ardour:
        kill_ardour(a)
    print(json.dumps(meta), flush=True)
    return rc


# ------------------------------------------- as Ardour's user, beside it

def _bridge():
    from stem.bridge.ardour import ArdourBridge
    return ArdourBridge(rpc_timeout=20)


def lua_eval(code, timeout=20):
    """The eval side channel of scripts/record_build_eval.lua."""
    d = os.path.expanduser("~/.stem")
    try:
        os.remove(os.path.join(d, "eval.out"))
    except FileNotFoundError:
        pass
    tmp = os.path.join(d, "eval.lua.tmp")
    open(tmp, "w").write(code)
    os.rename(tmp, os.path.join(d, "eval.lua"))
    t = time.time()
    while time.time() - t < timeout:
        if os.path.exists(os.path.join(d, "eval.out")):
            time.sleep(0.05)
            return open(os.path.join(d, "eval.out")).read()
        time.sleep(0.1)
    return "TIMEOUT"


def ping(a):
    try:
        _bridge().get_session_overview()
        print("BRIDGE_UP", flush=True)
        return 0
    except Exception as e:  # noqa: BLE001
        print("no bridge:", str(e)[:120], flush=True)
        return 1


class Camera:
    """Editor for the build, mixer for mixing calls; pop-up windows hidden."""

    #: calls that add a track: the editor is fitted again before the next
    #: call. 2026-11-11, first live run: the six create_midi_track calls came
    #: inside the 4 s refit window, so the editor stayed empty until the drums'
    #: notes and the "tracks" caption sat over a blank editor.
    NEW_TRACK_TOOLS = frozenset({"create_midi_track", "create_audio_track", "import_audio_clip"})

    def __init__(self, act, mark):
        self.act, self.mark = act, mark
        self.view, self.last, self.prev = None, 0.0, None

    def before(self, tool, now):
        added, self.prev = self.prev in self.NEW_TRACK_TOOLS, tool
        if tool in BV.MIX_TOOLS and self.view != "mixer":
            self.act(("Common", "show-mixer"))
            self.view = "mixer"
        elif tool not in BV.MIX_TOOLS and tool not in BV.NO_VIEW_TOOLS and (
                self.view != "editor" or now - self.last > 4 or added):
            self.act(("Common", "show-editor"), ("Editor", "fit_all_tracks"), ("Editor", "zoom-to-session"))
            self.view, self.last = "editor", now


def traced(real, mark, camera=None, clock=time.time):
    """registry.execute wrapped: a camera move before each call, a trace line
    for its begin and end (args shortened: lists/dicts as <len>)."""
    depth = [0]

    def execute(tool, kw, c):
        top = depth[0] == 0
        depth[0] += 1
        try:
            if camera:
                camera.before(tool, clock())
            t0 = clock()
            mark("begin", tool=tool, top=top)
            r = real(tool, kw, c)
            short = {k: (v if not isinstance(v, (list, dict)) else f"<{len(v)}>") for k, v in kw.items()}
            mark("call", tool=tool, top=top, args=short, secs=round(clock() - t0, 2),
                 ok=not (isinstance(r, dict) and r.get("error")))
            return r
        finally:
            depth[0] -= 1
    return execute


def drive(a):
    tf = open(a.trace, "w")

    def mark(kind, **kw):
        tf.write(json.dumps({"t": time.time(), "kind": kind, **kw}, default=str) + "\n")
        tf.flush()

    def act(*names):
        for g, n in names:
            lua_eval("Editor:access_action('%s','%s') return 1" % (g, n))
    stop = threading.Event()
    seen = set()

    def hider():
        while not stop.is_set():
            try:
                for wid in xdo(a, "search", "--onlyvisible", "--name", ".").split():
                    nm = xdo(a, "getwindowname", wid).strip()
                    if BV.is_popup(nm):
                        xdo(a, "windowunmap", wid)
                        if nm not in seen:
                            seen.add(nm)
                            mark("hid", name=nm)
            except Exception as e:  # noqa: BLE001
                mark("hider_err", err=str(e)[:200])
            stop.wait(0.7)
    threading.Thread(target=hider, daemon=True).start()
    from stem.tools import registry
    registry.execute = traced(registry.execute, mark, Camera(act, mark))
    lua_eval("ArdourUI.config():set_open_gui_after_adding_plugin(false) return 1")
    act(("Common", "show-editor"))
    time.sleep(1)
    sys.path.insert(0, HERE)
    import memo_to_track
    mark("start", args=a.memo_args)
    rc = memo_to_track.main(a.memo_args)
    mark("done", rc=rc)
    act(("Common", "show-editor"), ("Editor", "fit_all_tracks"), ("Editor", "zoom-to-session"))
    time.sleep(2)
    stop.set()
    return rc or 0


def play(a):
    B = _bridge()
    xdo(a, "key", "Escape")
    B.locate(a.at)
    time.sleep(1)
    B.transport_play(from_start=False)
    time.sleep(a.seconds)
    B.transport_stop()
    return 0


# ------------------------------------------------------------------- cut

def cut(a):
    meta = json.load(open(os.path.join(a.workdir, "meta.json")))
    trace = BV.read_trace(meta["trace"])
    caps = BV.captions_for(trace, json.load(open(a.captions)) if a.captions else None)
    bpm = song_bpm(a.bpm, trace)
    rec = os.path.join(a.workdir, "rec_build.mp4")
    playv = os.path.join(a.workdir, "rec_play.mp4")
    for src, dst in ((meta["rec"], rec), (meta["play"], playv)):
        if not os.path.exists(dst):
            subprocess.run(BV.normalize_cmd(src, dst), check=True, timeout=900)
    # sync: the driver's editor <-> mixer switches are full-frame changes
    import numpy as np
    w, h, fps = 160, 90, 4
    raw = subprocess.run(["ffmpeg", "-v", "error", "-t", "1800", "-i", rec, "-vf",
                          f"fps={fps},scale={w}:{h},format=gray", "-f", "rawvideo", "-"],
                         capture_output=True, timeout=600).stdout
    F = np.frombuffer(raw, np.uint8).reshape(-1, h, w).astype(np.float32)
    diffs = np.abs(np.diff(F, axis=0)).mean(axis=(1, 2))
    marks = BV.trace_marks(trace)
    sync = BV.estimate_offset(BV.view_switches(trace), BV.frame_spikes(diffs, fps), marks["start"],
                              fallback=meta.get("rec_started"))
    plan = BV.cut_plan(trace, rec, playv, meta.get("play_offset", 0.6), sync["wall0"], a.workdir,
                       intro=a.intro, tail=a.tail, rec_seconds=video_seconds(rec), caps=caps, warp=not a.no_warp)
    if plan["lost_s"]:
        print(f"note: the build recording ends {plan['lost_s']:.1f} s before the cut wanted it to", flush=True)
    for cmd in plan["commands"]:
        subprocess.run(cmd, check=True, timeout=600)
    lst = os.path.join(a.workdir, "vlist.txt")
    open(lst, "w").write(BV.concat_list(plan["parts"]))
    silent = os.path.join(a.workdir, "v_noaudio.mp4")
    subprocess.run(BV.concat_cmd(lst, silent), check=True, timeout=300)
    drop_s = a.drop_beat * 60.0 / bpm
    ass = os.path.join(a.workdir, "captions.ass")
    open(ass, "w").write(BV.captions_ass(trace, plan["pieces"], a.intro, a.tail,
                                         caps["drop"] + " · " + BV.mmss(drop_s), os.path.basename(a.song),
                                         command=a.command, caps=caps, groups=plan["segments"]))
    drift = (video_seconds(silent) or 0.0) - plan["end"]
    if abs(drift) > 0.1:
        print(f"note: the silent cut is {drift:+.2f} s off the plan; the drop's sound may not sit on the drop", flush=True)
    subprocess.run(BV.final_cmd(silent, a.memo, a.song, ass, a.out, a.intro, plan["build_end"], plan["end"], drop_s),
                   check=True, timeout=900)
    if not a.keep_parts:
        for p in plan["parts"] + [silent, lst]:
            os.remove(p)
    print(json.dumps({"out": a.out, "seconds": round(plan["end"], 2), "sync": sync, "lost_s": plan["lost_s"],
                      "drift_s": round(drift, 3), "pieces": len(plan["pieces"]),
                      "speeds": [round(x, 1) for x in BV.speeds(plan["segments"])]}), flush=True)
    return 0


# ------------------------------------------------------------------ main

def build_parser():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    def box(p):
        p.add_argument("--root", default=None, help="chroot holding Ardour (default: this machine)")
        p.add_argument("--display", type=int, default=91, help="X display number for Xvfb")
        p.add_argument("--userspec", default="1000:1000", help="Ardour's user inside the chroot")
    for name in ("seed", "record"):
        p = sub.add_parser(name)
        box(p)
        p.add_argument("--home", required=True, help="Ardour's HOME, as Ardour sees it")
        p.add_argument("--major", type=int, default=9, help="Ardour major version (config dir ardourN)")
        if name == "record":
            p.add_argument("--workdir", required=True)
            p.add_argument("--session", required=True, help="new session path, as Ardour sees it (replaced)")
            p.add_argument("--python", default=sys.executable, help="python with Stem's deps, for the driver")
            p.add_argument("--clicks", default=DEFAULT_CLICKS, help="x,y,wait;... clicks after launch ('' for none)")
            p.add_argument("--fps", type=int, default=6)
            p.add_argument("--max-minutes", type=float, default=25.0, help="cap on the build's recording")
            p.add_argument("--bpm", type=float, default=None, help="the song's tempo (default: the trace's set_tempo)")
            p.add_argument("--drop-beat", type=float, default=80.0, help="first drop's beat (hit: 80)")
            p.add_argument("--tail", type=float, default=12.0, help="seconds of the drop with sound")
            p.add_argument("--keep-ardour", action="store_true")
            p.add_argument("--dry-run", action="store_true", help="print the plan, run nothing")
            p.add_argument("memo_args", nargs="*", help="memo_to_track.py's arguments, after --")
    p = sub.add_parser("drive")
    box(p)
    p.add_argument("--trace", required=True)
    p.add_argument("memo_args", nargs="*")
    p = sub.add_parser("ping")
    box(p)
    p = sub.add_parser("play")
    box(p)
    p.add_argument("--at", type=float, required=True, help="seconds into the song")
    p.add_argument("--seconds", type=float, default=13.0)
    p = sub.add_parser("cut")
    p.add_argument("--workdir", required=True, help="the record step's workdir (meta.json, trace.jsonl)")
    p.add_argument("--memo", required=True, help="the voice memo (its sound under the title)")
    p.add_argument("--song", required=True, help="the mp3 the build exported")
    p.add_argument("--out", required=True)
    p.add_argument("--bpm", type=float, default=None, help="the song's tempo (default: the trace's set_tempo)")
    p.add_argument("--drop-beat", type=float, default=80.0)
    p.add_argument("--intro", type=float, default=4.0, help="seconds of memo title")
    p.add_argument("--tail", type=float, default=12.0)
    p.add_argument("--captions", default=None, help="JSON overriding stage caption texts (buildvideo.DEFAULT_CAPTIONS)")
    p.add_argument("--command", default=None, help="the command caption (default: from the trace)")
    p.add_argument("--keep-parts", action="store_true")
    p.add_argument("--no-warp", action="store_true", help="play the build at one speed (short stages lose their caption)")
    return ap


def main(argv=None):
    a = build_parser().parse_args(argv)
    return {"seed": lambda a: print(json.dumps(seed(a))) or 0, "record": record, "drive": drive, "ping": ping,
            "play": play, "cut": cut}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
