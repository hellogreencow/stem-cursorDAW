# NOTES

## Hum to track: one command (2026-11-04)

From a voice memo to an mp3, with a stock Ardour 9.8 running Stem's bridge on an
empty session:

    python scripts/memo_to_track.py ~/oli_beatbox_nov4.m4a stem_oli_beatbox_track.mp3 \
        --render-dir /home/user/ardtest/exp --host-prefix /srv/c9

(`--render-dir`/`--host-prefix` only when Ardour runs in a chroot, as on the
test box; `--mode groove|melody` overrides the auto pick; `--key G --scale minor`
sets the key of a groove-only track, default F minor.) It is `track_from_idea`
plus save, Ardour's own export, a 256k mp3 and a loudness / true-peak print.

The build video (optional) is the same run under Xvfb with ffmpeg x11grab on the
display (6 fps), captions written from a per-call trace (tool, args, time), then
cut: ~4 s of the raw memo, the build at 2.5x, ~11 s of the result over the final
arrangement. The scripts used on 2026-11-04 (launch, trace driver, caption
writer) are in the task's live/ folder; the recipe is in LIVE_ARDOUR.md
("Screen recording").

Python deps for the ears / hum tools: numpy, scipy, librosa (pYIN, onsets),
soundfile; ffmpeg on PATH.
