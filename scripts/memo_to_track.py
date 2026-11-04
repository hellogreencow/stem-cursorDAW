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
    ap.add_argument("--auto-mix", action="store_true",
                    help="hit: let auto_mix listen to the first drop and fix the balance before the render")
    ap.add_argument("--render-dir", default=os.path.expanduser("~/.stem/renders"))
    ap.add_argument("--host-prefix", default="")
    a = ap.parse_args(argv)

    from stem.agent.loop import ToolContext
    from stem.bridge.ardour import ArdourBridge
    from stem.ears import analysis as A
    from stem.ears import hum as H
    from stem.tools import registry

    memo = os.path.abspath(a.memo)
    mode = a.mode
    if mode == "auto":
        mode = "melody" if H.voiced_share(H.load_audio(memo)) >= 0.35 else "groove"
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
    ctx = ToolContext(bridge=ArdourBridge(rpc_timeout=60))
    r = registry.execute("track_from_idea", kw, ctx)
    if r.get("error") or r.get("errors"):
        print(json.dumps(r, indent=1, default=str))
        return 1
    mixed = None
    if a.auto_mix and a.structure == "hit":
        roles = {"Drums": "kick", "Bass": "bass", "Lead": "lead", "Vocal": "vocal", "Stabs": "keys",
                 "Pad": "pad", "Beatbox": "perc"}
        mixed = registry.execute("auto_mix", {"start_beat": 80, "end_beat": 144, "tracks": list(roles),
                                              "roles": roles, "style": "hit", "max_rounds": 3,
                                              "song_end_beat": r["end_beat"]}, ctx)
    registry.execute("save_session", {}, ctx)
    end = r["end_beat"] + 6
    rr = ctx.bridge.render_audio(0, end, a.render_dir, "memo_to_track")
    wav = a.host_prefix + (rr.get("file") or os.path.join(a.render_dir, "memo_to_track.wav"))
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", wav, "-c:a", "libmp3lame",
                    "-b:a", "256k", a.out], check=True, timeout=600)
    x, sr = A.load(wav)
    print(json.dumps({"out": a.out, "mode": mode, "calls": r["calls"], "sections": r["sections"],
                      "structure": a.structure,
                      "auto_mix": mixed and {k: mixed.get(k) for k in ("score_before", "score_after", "stopped")},
                      "lufs": round(A.integrated_lufs(x, sr), 1), "true_peak_db": round(A.true_peak_db(x, sr), 2),
                      "groove": r.get("groove") and {k: r["groove"].get(k) for k in ("tempo", "counts", "motif")}},
                     indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
