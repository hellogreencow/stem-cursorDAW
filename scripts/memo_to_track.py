#!/usr/bin/env python3
"""One command from a voice memo to a finished track.

    python scripts/memo_to_track.py MEMO.m4a OUT.mp3 [--mode auto|melody|groove] [--key F --scale minor]

Needs a running stock Ardour (8.12 / 9.8) with Stem's bridge loaded and an
empty session open. MEMO is a hummed / sung hook (melody) or a groove sung
as syllables ("cha cha pon pon", groove); auto picks by how much of the memo
is voiced. Stem calls track_from_idea (the whole arrangement, live, one undo
takes it back), saves, renders the master through Ardour's own export and
encodes a 256k mp3, then prints the measured loudness and true peak.

--render-dir is where Ardour writes the WAV (a path Ardour can see); when
Ardour runs in a chroot, --host-prefix maps it to this machine (e.g.
--render-dir /home/user/ardtest/exp --host-prefix /srv/c9).
"""
import argparse
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))



#: under this many seconds of sound a memo is refused (hum.condition / voice_level)
MIN_ACTIVE_S = 0.25

def calibrate(ctx, r, a, registry, A, D=None):
    """Set the limiter ceiling, render the first drop, move the drop's drive
    so it measures --drop-lufs, and say what was measured."""
    from stem import ideas
    lim = ideas.HIT_LIMITER
    out = {}
    if a.ceiling is not None:
        registry.execute("set_plugin_parameter", {"track_id": "Master", "plugin": lim,
                                                  "parameter": "Threshold", "value": a.ceiling}, ctx)
        out["ceiling"] = a.ceiling
    if a.drop_lufs is None:
        return out
    # D: the drive the session has now (default: what build_hit wrote)
    from stem import dark, deep
    is_dark = r.get("mood") in ("dark", "deep")
    points = dark.dark_drive_points if is_dark else ideas.hit_drive_points
    if r.get("mood") == "deep":
        points = deep.deep_drive_points
    D = dict(D or r.get("drive") or (ideas.HIT_DRIVE_SURGE if r.get("sound") == "surge" else ideas.HIT_DRIVE))
    # (2026-11-07) up to 3 renders, and the last move is measured too: the dark
    # drop's first live run moved the drive after its second render and printed
    # a drive nobody had measured
    for k in range(3):
        rr = ctx.bridge.render_audio(ideas.H_DROP, ideas.H_BREAK, a.render_dir, f"drop_cal{k}")
        x, sr = A.load(a.host_prefix + rr["file"])
        got = A.integrated_lufs(x, sr)
        out.setdefault("measured", []).append({"drive": D["drop"], "drop_lufs": round(got, 2)})
        if abs(got - a.drop_lufs) < 0.4 or k == 2:
            break
        D = ideas.drive_for_lufs(D, got, a.drop_lufs)
        registry.execute("write_automation", {"track_id": "Master", "parameter": "plugin", "plugin": lim,
                                              "plugin_parameter": "Input Gain",
                                              "points": points(D)}, ctx)
    out["drive"] = D
    return out


def calibrate_quiet(ctx, r, a, registry, A, D, targets=None, passes=2):
    """(2026-11-10) --mood deep: bring the quiet sections to their targets.
    stem_flow's intro and breakdown measured -22 LUFS against -10 drops.
    Below the limiter's threshold its drive is plain gain, so each section's
    drive moves by (target - measured) dB, clamped to 0..20; each section is
    rendered alone (seconds, not the song) and measured again after a move.
    targets: [(drive key, start beat, end beat, LUFS)] (deep.DEEP_QUIET_LUFS,
    shifted by --quiet-offset). Returns {"targets", "measured", "drive"}."""
    from stem import deep
    lim = __import__("stem.ideas", fromlist=["HIT_LIMITER"]).HIT_LIMITER
    targets = targets if targets is not None else deep.DEEP_QUIET_LUFS
    D = dict(D)
    out = {"targets": {k: t for k, _, _, t in targets}, "measured": []}
    for k in range(passes):
        moved = False
        row = {}
        for key, b0, b1, target in targets:
            rr = ctx.bridge.render_audio(b0, b1, a.render_dir, f"quiet_{key}{k}")
            x, sr = A.load(a.host_prefix + rr["file"])
            got = A.integrated_lufs(x, sr)
            row[key] = {"drive": D.get(key), "lufs": round(got, 2)}
            if abs(got - target) >= 0.5 and k < passes - 1:
                D[key] = round(min(20.0, max(0.0, float(D.get(key, D["pre"])) + (target - got))), 2)
                moved = True
        out["measured"].append(row)
        if not moved:
            break
        registry.execute("write_automation", {"track_id": "Master", "parameter": "plugin", "plugin": lim,
                                              "plugin_parameter": "Input Gain",
                                              "points": deep.deep_drive_points(D)}, ctx)
    out["drive"] = D
    return out


def auto_mix_roles(r):
    """auto_mix's {track: role} for what track_from_idea built."""
    if r.get("mood") == "deep":
        roles = {"Drums": "kick", "Bass": "bass", "Chords": "pad", "Shaker": "tops"}
        if "Hook" in (r.get("parts") or []):
            roles["Hook"] = "lead"
        return roles
    if r.get("mood") == "dark":
        roles = {"Drums": "kick", "Bass": "bass", "Sub": "bass", "Chords": "keys", "Pad": "pad",
                 "Hats": "tops"}
        for v in (r.get("vocal_tracks") or [])[:1]:
            roles[v] = "vocal"
        return roles
    roles = {"Drums": "kick", "Bass": "bass", "Lead": "lead", "Stabs": "keys",
             "Pad": "pad", "Beatbox": "perc"}
    for v in (r.get("vocal_tracks") or ["Vocal"])[:1]:
        roles[v] = "vocal"
    return roles


def clip_args(r, a):
    """ffmpeg arguments for the --clip mp3: from --clip-before seconds before
    drop 1, --clip-length seconds long."""
    drop = next(s for s in r["sections"] if s["name"] == "Drop")
    t0 = max(0.0, drop["beat"] * 60.0 / r["bpm"] - a.clip_before)
    return ["-ss", f"{t0:.3f}", "-t", f"{a.clip_length:.3f}"]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("memo")
    ap.add_argument("out")
    ap.add_argument("--mode", choices=["auto", "melody", "groove"], default="auto")
    ap.add_argument("--key")
    ap.add_argument("--scale", choices=["major", "minor"])
    ap.add_argument("--bpm", type=float, default=None)
    ap.add_argument("--no-memo-audio", action="store_true")
    ap.add_argument("--structure", choices=["groove", "hit"], default="groove",
                    help="hit: a song (hook, chords, vocal, drop at 0:40) instead of the groove-first track")
    ap.add_argument("--phrase", default=None, help="hit: the 1-3 words Stem sings (default 'come a-live')")
    ap.add_argument("--mood", choices=["bright", "dark", "deep"], default="bright",
                    help="hit: bright (the pop hit: pluck hook, i-VI-III-VII), dark (a deep house drop "
                         "carried by kick + rolling bass, minor 9ths, your memo chopped as the hook) or "
                         "deep (the warm palette: fewer parts that flow, one legato bass, one sustained "
                         "voice-led pad, one smooth hook, the memo never pitched; stem/deep.py)")
    ap.add_argument("--clip", default=None,
                    help="hit: also write a short mp3 here: --clip-before seconds before drop 1 and the drop after it")
    ap.add_argument("--clip-before", type=float, default=8.0)
    ap.add_argument("--clip-length", type=float, default=25.0)
    ap.add_argument("--no-punch", action="store_true",
                    help="hit --mood dark: skip the punch moves after auto_mix (a cleaner low end: "
                         "the reese off the sub's octave, the sub 4 dB down; stem/dark.py DARK_PUNCH_EQ)")
    ap.add_argument("--check", action="store_true",
                    help="only check the memo (what Stem fixes in it, what it warns about) and exit; no Ardour")
    ap.add_argument("--sub-cut-db", type=float, default=None,
                    help="hit --mood dark: the punch moves' sub cut in dB (default -4, the most punch; "
                         "-2.5 is the middle ground with more low end; 0 leaves the sub alone)")
    ap.add_argument("--auto-mix", action="store_true",
                    help="hit: let auto_mix listen to the first drop and fix the balance before the render")
    ap.add_argument("--sound", choices=["auto", "surge", "stock"], default="auto",
                    help="hit: Surge XT + Stem's synthesized kit (surge) or the stock synths")
    ap.add_argument("--vocal", choices=["auto", "chops", "robot", "none"], default="auto",
                    help="hit: your memo's syllables tuned to the hook (chops), Stem's formant voice, or none")
    ap.add_argument("--reference", default=None,
                    help="hit + --auto-mix: match the drop's tonal balance to a target (e.g. house_drop)")
    ap.add_argument("--drop-lufs", type=float, default=None,
                    help="hit: render the first drop, then move the limiter drive so it measures this "
                         "(e.g. -9.5), before the final render")
    ap.add_argument("--ceiling", type=float, default=None, help="hit: the master limiter's ceiling (dB)")
    ap.add_argument("--quiet-offset", type=float, default=0.0,
                    help="hit --mood deep (with --drop-lufs): move the intro / verse / breakdown loudness "
                         "targets (stem/deep.py DEEP_QUIET_LUFS: -16 / -14.5 / -15.5 LUFS) by this many dB; "
                         "--no-quiet skips that calibration")
    ap.add_argument("--no-quiet", dest="quiet_offset", action="store_const", const=None,
                    help="hit --mood deep: leave the intro, verse and breakdown drives as built")
    ap.add_argument("--render-dir", default=os.path.expanduser("~/.stem/renders"))
    ap.add_argument("--host-prefix", default="")
    a = ap.parse_args(argv)
    if a.sub_cut_db is not None and not (-24 <= a.sub_cut_db <= 0):
        ap.error("--sub-cut-db is a cut: between -24 and 0")

    from stem.agent.loop import ToolContext
    from stem.bridge.ardour import ArdourBridge
    from stem.ears import analysis as A
    from stem.ears import hum as H
    from stem.tools import registry

    memo = os.path.abspath(a.memo)
    # the memo check (hum.condition): what was fixed before Stem listens, and
    # what could not be (short, quiet, noisy); a memo with no sound stops here
    y, check = H.load_memo(memo)
    print("memo check: " + json.dumps(check, default=str), file=sys.stderr, flush=True)
    if a.check:
        print(json.dumps({"memo": memo, "memo_check": check}, indent=1, default=str))
        return 0
    if check["active_s"] < MIN_ACTIVE_S:
        print(json.dumps({"error": f"the memo has no usable sound ({check['active_s']} s of it; "
                                   f"{'; '.join(check['warnings']) or 'nothing over the background'})",
                          "memo_check": check}, indent=1, default=str))
        return 2
    mode = a.mode
    if mode == "auto":
        mode = "melody" if H.voiced_share(y) >= 0.35 else "groove"
    kw = {("hum_path" if mode == "melody" else "groove_path"): memo}
    for k in ("key", "scale", "bpm"):
        if getattr(a, k):
            kw[k] = getattr(a, k)
    if a.no_memo_audio:
        kw["use_memo_audio"] = False
    if a.structure == "hit":
        kw["structure"] = "hit"
        if a.phrase:
            kw["phrase"] = a.phrase
        kw["sound"], kw["vocal"] = a.sound, a.vocal
        if a.mood != "bright":
            kw["mood"] = a.mood
    ctx = ToolContext(bridge=ArdourBridge(rpc_timeout=60))
    r = registry.execute("track_from_idea", kw, ctx)
    if r.get("error") or r.get("errors"):
        print(json.dumps(r, indent=1, default=str))
        return 1
    mixed = None
    if a.auto_mix and a.structure == "hit":
        roles = auto_mix_roles(r)
        am = {"start_beat": 80, "end_beat": 144, "tracks": list(roles), "roles": roles,
              "style": {"dark": "dark", "deep": "deep"}.get(r.get("mood"), "hit"),
              "max_rounds": 3, "song_end_beat": r["end_beat"]}
        if a.reference:
            am["reference"] = a.reference
        mixed = registry.execute("auto_mix", am, ctx)
    punch = None
    if a.structure == "hit" and r.get("mood") == "dark" and not a.no_punch:
        from stem import dark
        punch = dark.apply_punch(lambda t, kw: registry.execute(t, kw, ctx), sub_cut_db=a.sub_cut_db)
    drive = None
    if a.structure == "hit" and (a.drop_lufs is not None or a.ceiling is not None):
        drive = calibrate(ctx, r, a, registry, A)
    quiet = None
    if (a.structure == "hit" and r.get("mood") == "deep" and a.quiet_offset is not None
            and a.drop_lufs is not None):
        from stem import deep
        D = (drive or {}).get("drive") or r.get("drive") or dict(deep.DEEP_DRIVE)
        targets = [(k, b0, b1, t + a.quiet_offset) for k, b0, b1, t in deep.DEEP_QUIET_LUFS]
        quiet = calibrate_quiet(ctx, r, a, registry, A, D, targets)
    registry.execute("save_session", {}, ctx)
    end = r["end_beat"] + 6
    rr = ctx.bridge.render_audio(0, end, a.render_dir, "memo_to_track")
    wav = a.host_prefix + (rr.get("file") or os.path.join(a.render_dir, "memo_to_track.wav"))
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", wav, "-c:a", "libmp3lame",
                    "-b:a", "256k", a.out], check=True, timeout=600)
    clip = None
    if a.clip and a.structure == "hit":
        ca = clip_args(r, a)
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *ca, "-i", wav, "-af",
                        "afade=t=out:st=%.3f:d=1.5" % (a.clip_length - 1.5), "-c:a", "libmp3lame",
                        "-b:a", "256k", a.clip], check=True, timeout=300)
        clip = {"out": a.clip, "from_s": float(ca[1]), "seconds": a.clip_length}
    x, sr = A.load(wav)
    print(json.dumps({"out": a.out, "clip": clip, "mood": r.get("mood", "bright"), "key": r.get("key"),
                      "progression": r.get("progression"), "hook": r.get("hook"), "parts": r.get("parts"),
                      "voicings": r.get("voicings"), "instruments": r.get("instruments"), "mode": mode, "calls": r["calls"], "sections": r["sections"],
                      "structure": a.structure,
                      "auto_mix": mixed and {k: mixed.get(k) for k in ("score_before", "score_after", "stopped", "tonal")},
                      "drive": drive, "quiet": quiet, "punch": punch, "sound": r.get("sound"), "vocal": r.get("vocal"),
                      "memo_check": {k: check.get(k) for k in ("applied", "warnings", "snr_db", "active_s")},
                      "lufs": round(A.integrated_lufs(x, sr), 1), "true_peak_db": round(A.true_peak_db(x, sr), 2),
                      "groove": r.get("groove") and {k: r["groove"].get(k) for k in ("tempo", "counts", "motif")}},
                     indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
