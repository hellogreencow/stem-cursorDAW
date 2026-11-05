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
