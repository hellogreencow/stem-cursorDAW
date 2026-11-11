# NOTES

## A new memo: the memo check (2026-11-09)

Every threshold in stem/ears/hum.py is relative to the memo's loudest moment
(syllables 20 dB under it are breath, notes 35 dB under it are room), so one
loud non-voice event broke them: an 8 ms tap on the phone (starting the
recording, a knock) on a synthetic sung beatbox took `syllable_onsets` from 17
syllables (F1 1.0) to 1 (F1 0.0 with the tap at 0.05 s, 0.11 at 3.0 s).

`hum.condition(y)` (inside `load_audio`, so import_hum, track_from_idea and
render_memo_chops all get it) fixes what it finds and names each fix: a DC
offset, rumble under 60 Hz (handling / wind; a 70 Hz high-pass), and bumps (a
run of 20 ms frames 12 dB over the voice's level lasting at most 50 ms, brought
down to the voice's level). It warns about what it can't fix: short (under 1 s
of sound), quiet (recorded peak under -40 dBFS), noisy (voice under 20 dB over
the background). `load_memo(path)` returns the report too.

Measured on synthetic memos with ground truth (seeds 3-5, tests/test_memo_check.py):
- a tap at 0.05 s / 3.0 s: syllable F1 0.0 / 0.11 -> 0.97 / 1.0;
- a hummed melody with a tap: 1.0 before and after (melody notes use a 35 dB
  window, so a tap didn't break them);
- white noise at 10 dB SNR: F1 0.94-0.97 with no fix (the onset detector copes),
  so there's no denoiser; it's flagged "noisy";
- DC +0.2 and 12 Hz rumble: removed, F1 unchanged at 1.0.

Oli's memo (Nov 4) passes through bit-identical (nothing applied, no warnings,
33.5 dB over the background, 5.2 s of sound), so every song built from it is
unchanged.

memo_to_track prints the check to stderr, carries it in its summary
(`memo_check`), and refuses a memo with under 0.25 s of sound (exit 2, with
the reason). `--check` checks a memo without Ardour:

    python scripts/memo_to_track.py new_memo.m4a out.mp3 --check

## Build video: one script (2026-11-09)

"Watch Stem build a song in Ardour" is reproducible from the repo now:
`scripts/record_build.py` (the steps) and `stem/buildvideo.py` (the pure parts:
stage captions, sync, cut list, every ffmpeg command line). Two commands:

    python scripts/record_build.py record --workdir /tmp/bv --root /srv/c9 \
        --home /home/user/ardtest/h9 --session /home/user/ardtest/sess/dark_rec \
        -- ~/oli_beatbox_nov4.m4a /tmp/bv/song.mp3 --structure hit --mood dark --auto-mix \
           --reference house_drop --render-dir /home/user/ardtest/exp --host-prefix /srv/c9
    python scripts/record_build.py cut --workdir /tmp/bv --memo ~/oli_beatbox_nov4.m4a \
        --song /tmp/bv/song.mp3 --out /tmp/bv/stem_build.mp4

`record` seeds a dialog-free headless Ardour (no first-run wizard, Dummy engine
autostart, real-level export preset), installs the bridge behind the recording's
eval side channel (`scripts/record_build_eval.lua`, used only for camera work:
show-editor / show-mixer / fit / zoom, and to keep plugin GUIs closed), launches
Ardour on Xvfb, grabs the display (x11grab, 6 fps, `.ts` so a stopped recording
stays readable), runs memo_to_track with every Stem call traced (one JSON line
per call, nested calls marked `top: false`), hides plugin pop-up windows as they
appear, then records the drop's playback separately (12 fps, ffmpeg's own `-t`)
and kills Ardour. `--root` is the chroot (leave it out when Ardour runs on the
machine itself); `--home`/`--session` are paths as Ardour sees them; the home
must already have Stem's loader registered (LIVE_ARDOUR.md, "Bridge loading").
`--dry-run` prints the plan.

`cut` lines the trace up with the video (the editor <-> mixer switches are
full-frame changes; with none matched it falls back to the recorder's start
time and says so), then cuts: 4 s of the memo with its sound under a title, the
build (22 s), auto_mix (7.5 s), the finish (4.5 s), 12 s of the drop with
sound. Caption texts default to the dark build's; `--captions x.json` overrides
any (keys in `buildvideo.DEFAULT_CAPTIONS`, e.g. `chords`, `title`).

Checked 2026-11-09, without Ardour: `cut` on the 2026-11-08 recording's real
trace (the stem_dark_build.mp4 run) wrote captions byte-identical to that
video's, and with stand-in recordings (ffmpeg test patterns, the raw ones were
deleted) produced a 50.0 s 1280x720 h264 + aac file like the original, the memo
under the title, silence over the build, the drop at the end (mean -11.5 dB).
`record` was first run live on 2026-11-11 (below).

### Build video: the first live run (2026-11-11)

`record_build.py record` ran live for the first time (the deep song, the stem_flow_v2 command), three
times. `record` itself worked first try (seed, launch, bridge up, x11grab, drive, playback, kill:
exit 0, 4.5 min). `cut` had five bugs, all fixed with tests (tests/test_record_build.py):

- **Sync matched 2 of 10 by accident.** `estimate_offset` looked for each switch's screen change near
  `driver start + 2 s`; live the driver's start mark came 4.2 s after the recorder (imports) and the
  real offset was 0.2-0.6 s after the recorder's start for all 10 switches. It now takes the offset
  most switches agree on (within 0.6 s), searched around the recorder's start: 10/10, spread 0.55 s.
- **Every sped-up piece ran too long.** `segment_cmd` put `-t out*speed` after `-i` (an output limit),
  so a 2.6x piece ran 2.6x its length; the pieces summed to 89.8 s and the final `-t 50` hid it (the
  drop's sound would have played over build footage). Now `-t` limits the input and `-frames:v` the
  output; `cut` prints a note when the silent cut is >0.1 s off its plan. The Nov 8 cut_video.py had
  the same line, and the Nov 9 test-pattern check could not see it.
- **The recording lost its tail.** The stop's `pkill -INT -f "ffmpe[g] -loglevel ..."` also matched the
  `timeout -k 5 N ffmpeg ...` wrapper, which forwards SIGINT: ffmpeg got two, "Immediate exit
  requested", no trailer, ~5 s of frames gone. The pattern is anchored now (`^ffmpe[g] ...`), and
  `cut` keeps its segments inside the recording (`clamp_segments`, `lost_s` in its output).
- **Short stages lost their captions.** The deep build writes bass, pad and hook in ~1 s each; at one
  build speed their captions lasted 0.4 s and `merge_stages` folded them away. The build segment is now
  cut at its stage changes and each piece gets its own speed (`build_spans`, `warp_segment`: at least
  1.4 s per labelled stage, never slower than 0.7x, whole frames, same total); `--no-warp` is the old way.
- **Dark captions on a deep song, 123 bpm.** Captions now follow the trace's `--mood`
  (`buildvideo.DEEP_CAPTIONS`, filled with the presets the run actually loaded: Sub 3, MKS-70 Warm Pad,
  Owl), stages cover Shaker / Chords / Hook notes, and the drop's time comes from the trace's
  `set_tempo` (122) unless `--bpm` is given.
- Camera: six `create_midi_track` calls in 2.5 s sat inside the 4 s refit window, so the editor was
  empty under the "tracks" caption; it refits after every call that adds a track now.

Pop-ups: the hider unmapped the Riser's ZynAddSubFX GUI (and, in an earlier take, Ardour's Import
dialog); stills around it in the cut show none.

The result, /home/user/tab/files/stem_flow_build.mp4 (third take, all fixes in): 50.0 s, 1280x720
h264 + aac, 2.1 MB. 0-4 s the memo with its sound (-37 dB mean) under its title; 4-38 s the build
(x2.8 build with each stage >= 1.4 s, x19 auto_mix, x11 finish), silent (max -91 dB), 14 stage
captions; 38-50 s playback from 2 s before drop 1 at 0:39, -10.4 LUFS in the 2 s before, -10.9 LUFS
in the drop, peak -1.1 dBFS. Checked over all 1200 frames: none dark (min mean luma 43), no frame
identical to the one before for 0.5 s, and the only stretch nearly still for over a second is the
memo title (0-4 s). The take's song (same command as stem_flow_v2) measured -12.2 LUFS, TP -1.4 dBTP
from the mp3, 2:32; it was not kept. Commands: NOTES "Build video: one script" with `--mood deep`
memo_to_track arguments; `--bpm` is not needed.

## Dark punch: the sub cut is a flag (2026-11-09)

`--sub-cut-db` (memo_to_track, hit --mood dark) / `dark.apply_punch(sub_cut_db=)`
sets the punch moves' sub cut: default -4 (crest 9.51 on drop 1, the lightest low
end), `-2.5` the middle ground (9.44 live on 11-08, more weight), `0` leaves the
sub alone. A boost or a cut past -24 is refused. Not rendered.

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
arrangement. Since 2026-11-09 that is `scripts/record_build.py` ("Build video:
one script", above); the recipe and gotchas are in LIVE_ARDOUR.md ("Screen
recording").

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

## The hit's sound: Surge XT, a synthesized kit, his voice, reference ears (2026-11-04)

Oli on v1 of the hit: "Your song sounds like shit, but it's still really cool." The
writing stayed; the sources and the mix target changed.

    sudo chroot /srv/c9 apt-get install -y ./surge-xt-linux-x64-1.3.4.deb   # official release .deb
    python -m stem.surge install --dest ~/.lv2 --patches /usr/share/surge-xt/patches_factory
    python -m stem.kits install                                              # adds the Punch House Kit
    # restart Ardour, then:
    python scripts/memo_to_track.py ~/oli_beatbox_nov4.m4a stem_oli_hit_v2.mp3 --structure hit \
        --sound surge --vocal chops --auto-mix --reference house_drop --drop-lufs -9.5 --ceiling -1.8 \
        --render-dir /home/user/ardtest/exp --host-prefix /srv/c9

- `stem/surge.py`: Surge XT's LV2 has one preset, so Stem writes "Stem <role>: <patch>"
  presets whose state is the factory patch (JUCE's StateString key, JUCE base64 of the
  .fxp minus its 60-byte header). Checked live: 28 presets rendered the same phrase
  with centroids from 46 Hz (Sub 1) to 3 kHz (Japanese Unison), so each loads its patch.
  The bridge counts Surge as an instrument (Ardour 9.8 lists it as category "Plugin").
- `stem/drumsynth.py` + "Stem Punch House Kit" (drumkv1): every drum synthesized by Stem.
- `stem/ears/chops.py` + `render_memo_chops`: the memo's syllables ringing at the hook's
  notes through a Karplus-Strong resonator; replaces the formant robot voice in the hit
  (`vocal="robot"` keeps it).
- `stem/ears/reference.py` + `auto_mix(reference="house_drop")`: the target and the
  master tonal-match EQ (kept only when the distance drops). Sources and licences are
  in `stem/data/tonal_targets/house_drop.json`.


## v3: tone at the source, punch back (2026-11-05)

v2 measured 5-9 dB brighter than the reference at 1-4 kHz and 8-16 kHz with a crest of 9.1 dB
(reference 10.9), and the master EQ (capped at -9 dB/band) could not fix it. v3 fixes it in the parts:

- `reference.py`: the curve and the distance stop at the target's `cutoff_hz` (16 kHz: the reference
  mp3s are encoder low-passed there), so a mix's content above it is neither "too bright" nor dilutes
  the rest. `band_power`, `region_gaps`, and `source_moves`: from each part's solo band powers, a
  region's excess over the target is shared out to the parts that carry it, biggest first, each down to
  its role's cap (the kick is only ever cut under 50 Hz: its click is the punch). Cuts only.
- `auto_mix(reference=..., tonal_source=True)`: after the balance rounds, `source_tone` puts those cuts
  on the parts' EQs (adding to a cut already in the same section), listens again and re-runs the
  balance rules. `tonal_master=False` skips the master EQ fallback.
- The balance rules measure a part's level below 2 kHz (`body_lufs`) when it has a body (body within
  10 LU of its loudness; hats/shakers are measured whole), so cutting a lead's top end no longer makes
  the hit balance push its fader back up.
- The hit prefers the warmer Surge pluck (`HIT_SURGE_PREFER`, Nice Pluck 1), bakes v3's measured
  source EQs into `HIT_TONE_EQ`, and drives the drop limiter 8.5 dB (was 9.0 default / 11.9 calibrated).

Measured v2 -> v3 (mp3s, 16 kHz-capped metric): distance in the loudest 30 s 5.1 -> 4.2 dB, drop 2
5.3 -> 4.0, drop 1 3.9 -> 4.1; 8-16 kHz +8.1 -> +3.9 dB, 1-3 kHz +5.7 -> +2.1, 4-6 kHz +4.4 -> -0.3,
40-50 Hz +6.3 -> +4.4, but 315-800 Hz +2.2 -> +6.8 (the top's share fell; the DX EP keys carry it);
crest 9.1 -> 10.7/10.8 dB; drops -9.8/-9.5 -> -10.7/-11.0 LUFS; true peak -1.5 -> -1.2 dBTP.
Not verified by ear. Live, the swap of the lead patch was done with a Lua eval (`load_preset` on the
Surge insert); a Stem tool for swapping an instrument preset does not exist yet.


## v4: swap a sound live, the keys' mud, louder drops (2026-11-06)

- `set_instrument_preset(track_id, preset, plugin=None)`: loads another preset on a track's instrument
  live (bridge `set_instrument_preset`; matched exactly, without case, as the patch after "role: " in
  Stem's Surge presets, or contained; "Keys/EP 1" finds "Stem keys: EP 1"). Undo loads the preset that
  was loaded before. Live on 9.8: DX EP -> EP 1 -> Soft Suitcase on the hit's keys, each read back from
  the overview and rendered differently, and undo put EP 1 back. Verification now names the preset
  ("Surge XT [Stem keys: DX EP] -> Surge XT [Stem keys: EP 1]"). A Surge factory patch that is not in
  Stem's preset bundle yet needs `python -m stem.surge install --extra role=Category/Patch` and a restart.
- `auto_mix(tonal_spans=[[a, b], ...])`: the source-tone pass pools each part's solo band powers over
  more stretches (by duration), so a part that plays only there is cut too. The hit's keys play under
  drop 1 only; with drop 1 added they carried 25% of the extra 315-800 Hz and got -6 dB at 500 Hz.
- A role's cap in `SOURCE_CAPS` is now a part's whole cut in a region (`cap_db` on each move;
  `_eq_cut` never stacks past it and never makes a deeper hand-made cut shallower).
- `region_carriers`: the balance re-run after the source cuts no longer brings up a part that carries
  >= 20% of a region still over the reference (the first v4 pass put the hats up 12 dB; air +4.9 -> +7.5).
- `stem/ears/loudness.py`: `next_drive` / `pick_drive` search the limiter drive on every drop, measured
  after the mp3 encode, for the loudest setting that keeps a crest floor and the true-peak ceiling.

Measured v3 -> v4 (mp3s, `live/drops.py` method): drops -10.71/-11.02 -> -10.43/-10.58 LUFS; crest
10.67/10.80 -> 10.55/10.51 dB; true peak -1.23 -> -1.02 dBTP; 315-800 Hz vs reference: loudest 30 s
+6.81 -> +5.79, drop 1 +6.72 -> +5.77, drop 2 +4.94 -> +4.85, verse +8.48 -> +6.10; distance in the
loudest 30 s 4.18 -> 3.96 dB (drop 2 3.95 -> 4.06). A small step, not the fix: the lead (Surge Nice
Pluck 1, 95% of its power in 315-800 Hz even after -9 dB at 500 Hz) carries about half of the region.
Tried and backed out: Saw Pluck on the lead (centroid 1.0 vs 0.5 kHz) took little off 315-800 Hz once
level-matched and put 8-16 kHz up ~2 dB. Muting the reverb bus moved 315-800 Hz by 0.03 dB: not the
source. Renders of the same session differ by about 0.1-0.5 dB per region from run to run, so single
before/after reads inside auto_mix are noisy. Not verified by ear.

## The warm palette: --mood deep (2026-11-09)

Oli on the dark song (stem_dark_drop / _v2): "It's shit. Weird instruments that don't flow. The
steel drums is not the way to go". What read as a steel drum, measured on the dark song's solo
renders (drop 1, 31 s each; LIVE_ARDOUR.md "Warm palette"): the **Vocal Chops**. Stem's
`ears/chops.py` strikes each memo syllable through a tuned Karplus-Strong comb (plus one an octave
up) at A4-D5, the steel pan's tenor register: attack ~50 ms, 20 dB down in ~0.5 s, and in several
notes the 3rd or 4th harmonic louder than the note (C5: H3 0 dB, H1 -15 dB), the pan's
octave-and-twelfth tuning. Around them two more struck parts: the stabs (Soft Suitcase, a Rhodes
that falls 10.8 dB while held, gated to 0.6) and the five-notes-a-bar staccato reese. The same
onset detector counted 62 / 61 / 20 note starts in 31 s on the bass / chords / chops; nothing
sustained carried the drop.

`track_from_idea(structure="hit", mood="deep")` (stem/deep.py) keeps the hit's sections and
calibration and swaps the palette: Drums (Deep Dark Kit kick + clap), Shaker (16ths on note 82 +
offbeat hats), ONE round legato bass (Surge "Sub 3"; roots A F D E with a passing tone into each
leap; overlapping only into a new pitch, see `legato`), ONE pad holding hand-voiced chords
(MKS-70 Warm Pad: Am9 G3 B3 C4 E4 / Fmaj9 G3 A3 C4 E4 / Dm9 F3 A3 C4 E4 / Em11 G3 A3 D4 E4, two
bars each, 3/3/2/2 notes held across the changes, E4 for the whole loop), ONE slow stepwise hook
(Sine Lead: E G A | A B C | C B A | B A G, from drop 1's second half, all of drop 2). No chops; the
memo only as itself, shelved -12 dB under 250 Hz and over 3 kHz at -22 LUFS. A minor, 122 bpm.
Patches came from a live audition by measurement (`deep.is_warm`: refuse a sound that drops more
than 6 dB while the key is held, inharmonicity over 0.05, centroid over 1 kHz).

    python scripts/memo_to_track.py ~/oli_beatbox_nov4.m4a stem_flow.mp3 --structure hit --mood deep \
        --auto-mix --reference house_drop --drop-lufs -10.2 --ceiling -1.6 --clip stem_flow_clip.mp3 \
        --render-dir /home/user/ardtest/exp --host-prefix /srv/c9

Measured (stem_flow.mp3; drop 1 / drop 2): -10.3 / -10.4 LUFS, crest 9.50 / 9.64 dB, true peak
-1.47 dBTP; distance to house_drop 2.77 dB (dark v1 3.1, v2 3.6); 300 Hz-2 kHz onsets 1.21 / 0.51
per s (dark v2 4.13 / 1.86). Sections: intro -22.0, verse -16.2, build -12.9, breakdown -22.5,
build 2 -12.8, outro -13.5, whole -12.0. Open: nobody has listened; the intro and breakdown are
very soft (12 LU under the drops); whether a sine hook reads smooth or whistly is an ear call;
the Deep Dark Kit's kick is still tuned to A1 under F, D and E bars.

### Warm palette v2: no dropouts, an untuned kick, a hook that isn't a whistle (2026-11-10)

Polish of `--mood deep` on its measured weak spots (stem_flow.mp3 -> stem_flow_v2.mp3, same command):

- **No dropouts.** stem_flow's intro and breakdown were the pad alone at -22.0 / -22.5 LUFS, 12 LU
  under the drops. Now the shaker (soft, velocity 50) and the legato bass play the intro (bass from
  beat 8) and the breakdown, the intro's pad low-pass opens 900 -> 1400 Hz (was 500 -> 1000), and
  `deep_drive_points` holds its own limiter drive over the intro and the whole breakdown (the dark
  curve ramped break -> build across breakdown + build 2). `memo_to_track` then runs
  `calibrate_quiet`: renders the intro, verse and breakdown alone (seconds each), moves each drive
  by target - measured (clamped 0..20 dB; under the threshold the drive is plain gain) and measures
  again. Targets `deep.DEEP_QUIET_LUFS`: -16 / -14.5 / -15.5; `--quiet-offset` shifts them,
  `--no-quiet` skips it.
- **Bass and hook in step with the pad.** The build-2 bass started its own loop on A at beat 192
  while the pad (looping since the breakdown, 144) was on Dm9: two bars of A under Dm9 and F under
  Em11. `deep_bass` / `deep_hook` take `loop_start`; the breakdown hook had the same slip.
- **Untuned kick.** The Deep Dark Kit's kick is an A1 that rings ~470 ms (within 20 dB of its peak;
  -2.9 dB at 150 ms), nearly the whole beat, a held A under F, D and E. The **Stem Deep Round Kit**
  is the same kit with `stem_deep_kick.wav` (`drumsynth.DEEP_KICK`): 52 Hz, a 12 ms sweep, 45 ms
  hold, 55 ms decay: ~205 ms ring, -16 dB at 150 ms (`drumsynth.tonal_ring`). A first take
  (12 ms hold, 70 ms decay, more knock and click) had 3.9 dB less under 120 Hz and the drop went
  +5 to +8 dB over the reference at 0.8-4 kHz (drive and auto_mix made up the low end with the
  drums, which made 99% of that band in a solo render); the final one is within 1.5 dB of the dark
  kick's low end.
- **Hook: Owl, not Sine Lead.** On a held E4, Sine Lead's harmonics sum to -28 dB under the
  fundamental and Smoothness World Cup's to -25: near-pure sines at 330-520 Hz, a whistle
  (`deep.reads_as_whistle`: over 250 Hz with harmonics under -20 dB). Calf Saturator "warm" left
  them at -30 / -19. Surge "Owl": harmonics from -9 (H2) down to -28 (H8), -7 dB in all, inharm
  0.003, centroid 226 Hz, holds (-1.6), 50 ms attack, 0.5 s release; it sounds an octave under the
  note, so the hook is written an octave up (`DEEP_HOOK_OCTAVE`) and sounds E4-C5 as before. Same
  slow line. Without Owl installed it falls back to Sine Lead at its written octave.

Measured on stem_flow_v2.mp3 (v1 -> v2; nobody has listened by ear): intro -22.0 -> -16.3, verse
-16.2 -> -14.8, build -12.9 -> -13.1, drop 1 -10.3 -> -10.3, breakdown -22.5 -> -15.5, build 2
-12.8 -> -13.2, drop 2 -10.4 -> -10.5, outro -13.5 -> -15.8 LUFS; true peak -1.47 -> -1.37 dBTP; crest
9.50 / 9.64 -> 9.55 / 9.77 dB. Distance to house_drop got **worse**: loudest 30 s 2.76 -> 3.39, drop 1
2.76 -> 3.44, drop 2 3.01 -> 3.57 dB. The shorter kick carries less low end: the drop needed 12.4 dB
of limiter drive (v1 7.7) to reach -10.3, and 40 Hz (+8.3) and 0.8-4 kHz (+3.4 to +6.1) now take a
bigger share. A wider Drums cut (1.8 kHz -6 dB, 2 oct) and a shaker 4.5 kHz cut measured no better
(3.42) and were backed out. Open: the reference trade-off of the untuned kick; whether Owl reads
smooth; the outro is now 5.5 LU under the drops.

## The dark drop: --mood dark (2026-11-07)

Oli on the bright hit (v1-v4): "The drop sucks it sounds like Mario kart music". The cause: a bright
pluck playing a busy six-note melody over i-VI-III-VII (the video-game "victory" move), a bouncy
offbeat bass, clean dry synths. `track_from_idea(structure="hit", mood="dark")` (stem/dark.py) is a
new song in the same sections: A minor (any minor key), 123 bpm, Am9 Am9 Dm9 Dm9 (breakdown Am11
Fmaj7 Dm9 Em7) voiced C3-G4 on Soft Suitcase + Moody Statement, low-passed (Music bus, never above
3.2 kHz) and pumping; the drop carried by a kick tuned to A1 (Stem Deep Dark Kit) and Surge
"Evilous" rolling five notes a bar off the kick, saturated, its low-pass opening every two bars, a
sub under it; clap 2 and 4, soft offbeat hats, a snare roll only in the builds; the memo's
syllables on a 3-note minor call (A4 C5 A4 / A4 C5 E4 / A4 C5 D5 / C5 A4 F4); a beat of silence
before each drop; drop 2 adds the bass an octave up distorted and a second chop answer. No lead.

    python scripts/memo_to_track.py ~/oli_beatbox_nov4.m4a stem_dark_drop.mp3 --structure hit \
        --mood dark --auto-mix --reference house_drop --drop-lufs -10.2 --ceiling -1.6 \
        --clip stem_dark_drop_clip.mp3 --render-dir /home/user/ardtest/exp --host-prefix /srv/c9

`--clip` writes the 8 s before drop 1 and 17 s of it (`--clip-before`, `--clip-length`).
Measured on the 256k mp3 (run 5, the one shipped; drop 1 / drop 2): -10.0 / -9.7 LUFS, crest
9.1 / 9.2 dB, true peak -1.39 dBTP; spectral centroid 166 / 211 Hz (v4 282 / 301); share of
20-120 Hz -1.1 / -1.8 dB (v4 -2.1 / -2.1); 1-6 kHz -16.9 / -15.9 (v4 -16.3 / -14.4); 6-16 kHz
-26.1 / -25.4 (v4 -20.2 / -20.2); distance to house_drop 3.1 / 3.5 dB (v4 3.9 / 4.1). Sections:
intro -16.7, verse -14.3, build -12.0, breakdown -19.0, build 2 -11.9, outro -12.0 LUFS.
Live bugs fixed: see LIVE_ARDOUR.md "Dark drop". Open: crest misses 9.5 (the limiter does ~5 dB
at -10 LUFS on this dense, saturated low end; shorter bass notes and the bass 2.5 LU under the
kick measured no better), and nobody has listened by ear.

### Dark drop punch (2026-11-08)

`memo_to_track --mood dark` now runs `dark.apply_punch` after auto_mix (`--no-punch` skips it):
the reese and its grit layer get a low shelf -10 dB at 100 Hz (they leave the sub's octave to the
sub), the sub comes down 4 dB at 60 Hz. Drop 2 drives 0.8 dB under drop 1 (`drop2_offset`).
`add_master_chain(clip_db=-3)` adds a Calf PsyClipper before the compressor and limiter; off in the
dark build (measured: +0.15 dB crest alone, and it took back the low-end gain when stacked).
Rebuilt with it (stem_dark_drop_v2): crest 9.1 / 9.2 -> 9.6 / 9.7 dB at -10.1 / -9.9 LUFS, -1.31 dBTP,
but a lighter low end (distance to house_drop 3.1 / 3.5 -> 3.6 / 4.3 dB). Why crest was low, the
experiment table and the rebuild's numbers: LIVE_ARDOUR.md "Dark drop punch".
