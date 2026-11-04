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

## The hit: structure="hit" (2026-11-04)

Oli on the groove-first track: "we need a strong hit, the one before was kinda like
a group of people with drums". Same memo, same one command, plus `--structure hit`:

    python scripts/memo_to_track.py ~/oli_beatbox_nov4.m4a stem_oli_hit.mp3 --structure hit \
        --auto-mix --render-dir /home/user/ardtest/exp --host-prefix /srv/c9

(`--phrase "hold on"` changes what Stem sings, default "come a-live".) From an agent:
`track_from_idea(groove_path=..., structure="hit")`, then
`auto_mix(start_beat=80, end_beat=144, style="hit", roles=...)` (see the script).

What the hit is (stem/ideas.py `build_hit`), at 121 bpm, 76 bars, 2:31:

| Section | Beats | Time | What |
|---|---|---|---|
| Intro | 0 | 0:00 | your memo, Rhodes chords behind a low-pass, your groove from bar 3 |
| Verse | 16 | 0:08 | kick, your groove, keys, held bass roots; clap from bar 9 |
| Build | 48 | 0:24 | melodic bass, the hook teased filtered, clap roll, riser, filter opens; half a beat of silence |
| Drop | 80 | 0:40 | kick+clap, your groove, offbeat hats (3 drum parts max), saw stabs + pad, pumped bass, lead hook, vocal doubled an octave down |
| Breakdown | 144 | 1:11 | keys + pad, the vocal alone with reverb, your memo echo, your chas |
| Build 2 | 176 | 1:27 | kick, clap roll, riser, filter |
| Drop 2 | 208 | 1:43 | the drop + the lead an octave up + a 3-voice vocal stack |
| Outro | 272 | 2:15 | kick, groove, keys closing down |

The hook: the rhythm of the first bar of your pons (at most 5) plus a landing note on
the next downbeat, as a two-bar call (scale degrees 5 5 3 5 b7 -> 8) and its answer
(b7 b7 5 3 4 -> 2) over i-VI-III-VII (Fm7 | Dbmaj7 | Abmaj7 | Eb). From Oli's memo:
C C Ab C Eb -> F, Eb Eb C Ab Bb -> G. The vocal sings the phrase on the last three
notes of the call and of the answer. The ears critic has a "hit" balance (lead -2 LU
and vocal -1.5 LU vs the kick, keys -7, pad -9) so auto_mix keeps them on top.
