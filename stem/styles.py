"""Genre playbooks: what a producer would reach for, checked against what is
installed in this session.

``get_style_guide("deep house")`` answers the question a chat agent has
before its first call — which tempo, which sounds, which patterns, how the
track should unfold — with concrete tool calls, so "make me a deep house
groove" comes out as a produced groove instead of a default beat.
"""
from typing import Optional

from . import sounds

#: Measured 2026-10-24 (LIVE_ARDOUR.md "Top end"): the Diplo and French house
#: drops sat ~15 dB under their total from 3 to 10 kHz. add_master_chain's
#: air shelf (4 dB at 6 kHz) lifts that 1-2 dB without moving 2-5 kHz; past
#: that the top has to come from the sources.
TOP_END = ("add_master_chain's air shelf is on by default (air_db 4 at 6 kHz): about "
           "+1.5 dB from 3-10 kHz, 2-5 kHz untouched. Want more? Brighten sources, not "
           "the shelf: open the lead's Cutoff / filter envelope, hats 1-2 dB up, the "
           "vocal chop's breath up a little. Measure 3-10 kHz against the total on the "
           "drop export; keep 2-5 kHz from climbing (that is harshness)")

#: Measured 2026-10-31 on stock Ardour 9.8 (LIVE_ARDOUR.md "Chop and stab top
#: end"): shelves and an exciter on the Diplo replay's chop and stab tracks,
#: drop exports. Too small in the whole drop to be a default; an opt-in.
#: Measured 2026-11-03 on 9.8 (LIVE_ARDOUR.md): with the limiter driven 5 dB everywhere before
#: the drop, the Diplo verse sat 1.8 LU under the drop; extra drive in the drop buys little once
#: the limiter works, so the contrast comes from the verse.
CONTRAST = ("make the drop land at least 3 LU over the verse by holding the verse back, not by "
            "pushing the drop: automate the master limiter's Input Gain (add_master_chain's "
            "x42-dpl) to about 2 dB of drive in the intro and verse, ramp it up through the build, "
            "and drive the drop harder (about 10 dB); pull the verse's Music bus down 2 dB with "
            "gain automation so the hook and chords grow into the drop. Measured: verse drive "
            "5 -> 3 put the drop 3.0 LU over the verse, 2 plus Music -2 dB 3.8 LU, with the drop's "
            "loudness, peak and 2-5 kHz unchanged")
CHOP_TOP = ("optional, if the chop reads dull: add_effect ACE EQ on each chop track as a "
            "high shelf (Filter H 1, Frequency H 7000, Gain H 8, the other bands off). "
            "Measured on the Diplo drop: the chop's own 3-10 kHz +4.6 dB with its 2-5 kHz "
            "share +0.4; the whole drop only +0.5 dB at 3-10 kHz, 2-5 kHz unmoved, "
            "+0.1 LU. A lower corner lifts 2-5 kHz (5 kHz: +1.2 dB on the chop); an "
            "exciter only adds fizz above 10 kHz. Not on the stabs: a shelf brightens "
            "Hard Saw itself but adds 2-5 kHz to the drop")

STYLES = {
    "moombahton": {
        "aliases": ["moombahton", "moombah", "diplo", "major lazer", "jack u", "jack ü",
                    "mad decent", "dembow", "dancehall", "reggaeton edm",
                    "moombahton drop"],
        "tempo": 104, "tempo_range": [98, 110], "meter": "4/4", "swing_percent": 51,
        "keys": ["G minor", "Bb major", "C minor", "D minor", "F minor"],
        "progressions": [
            {"chords": "Gm | Eb | Bb | F", "feel": "bright, summery minor pop loop (i-VI-III-VII)"},
            {"chords": "Gm | F | Eb | F", "feel": "rocking two-chord tension, dancehall"},
            {"chords": "Bb | F | Gm | Eb", "feel": "major lift, festival singalong"},
            {"chords": "Cm | Ab | Eb | Bb", "feel": "darker, Jack U style weight"},
        ],
        "roles": {
            "drums": "moombah_kit", "bass": "808", "lead": "pluck_lead", "stabs": "saw_stabs",
            "pad": "pad", "noise": "fx", "pitch_riser": "pitch_riser",
        },
        "parts": {
            "drums": {"tool": "insert_drum_pattern",
                      "styles": {"intro": "dembow", "groove": "moombahton",
                                 "breakdown": "moombahton_break", "build": "snare_roll",
                                 "drop": "moombahton"},
                      "tip": "Stem Moombahton Kit; phrasing gives a tom turnaround in bar 4 "
                             "and a tom fill in bar 8; air horn (58 long, 59 short) as "
                             "short-short-long on the drop's one and at phrase ends; impact "
                             "(57) + crash (49) on the one, reverse_crash (55) 4 beats before"},
            "bass": {"tool": "insert_bassline", "style": "808_glide", "octave": 1,
                     "setup": "create_midi_track with the Calf Monosynth and no preset, then "
                              "set_plugin_parameter plugin 0 for each BASS_808 value "
                              "(sound_setup.bass); add_drive amount=warm for grit",
                     "tip": "808_sub (no slides) in the verse, 808_glide in the drop; keep it "
                            "mono and pump it lightly (4-6 dB) from the kick"},
            "lead": {"tool": "insert_midi_notes",
                     "setup": "Calf Monosynth set with PLUCK_LEAD (sound_setup.lead)",
                     "tip": "a short catchy motif of 4-8 notes over 2 bars, minor pentatonic, "
                            "lots of rests (the space is the bounce); call in bar 1, answer "
                            "in bar 2; widen with add_effect delay (dotted 8th) or chorus"},
            "vocal_chop": {"tool": "render_vocal_chop",
                           "tip": "the signature drop hook: the same motif as the lead, sung "
                                  "by Stem's own voice in short syllables ('oh', 'ay', 'ya', "
                                  "'eh'), scoops into each note and falls at phrase ends, "
                                  "doubled wide (layers 2); follow_track=<lead> so the voice "
                                  "and the pluck play one hook; transpose 12 for a higher chop"},
            "shout": {"tool": "render_vocal_chop",
                      "tip": "a 'hey!' on the last beat of the build: text 'hey', layers 5, "
                             "one note around E4 with bend -5, breath 0.15 (a crowd shout)"},
            "stabs": {"tool": "insert_chords", "rhythm": "offbeat", "gate": 0.5,
                      "tip": "short off-beat chord stabs (the skank), mid register, quiet; "
                             "or leave chords to the breakdown"},
        },
        "sound_setup": {"bass": "BASS_808", "lead": "PLUCK_LEAD"},
        "movement": [
            "create_bus 'Music' with the melodic tracks (lead, chop, stabs, pad); drums and "
            "808 stay out of it",
            "build (4-8 bars): snare_roll, add_riser (noise + a saw gliding up), add_filter_sweep "
            "lowpass closing on Music, the kick out, a 'hey!' shout on the last beat, then a "
            "half beat of silence",
            "drop: everything back on the one with impact + crash + air horn; space between "
            "the chop's phrases is what makes it bounce: don't fill it",
            "half-time breakdown (moombahton_break) after the first drop, chords and a filtered "
            "chop, then a short build into the second drop with an extra layer (the chop an "
            "octave up, or the lead doubled)",
            "add_sidechain_pump on Music from the drums, depth 4-6 dB (lighter than French "
            "house); add_master_chain at the end, drive so the drop is the loudest section",
        ],
        "arrangement": [
            {"section": "Intro", "bars": 8, "what": "dembow, shaker, chords filtered, a chop teaser"},
            {"section": "Verse", "bars": 8, "what": "moombahton groove, 808_sub, sparse lead"},
            {"section": "Build", "bars": 4, "what": "snare_roll, riser, filter closing, 'hey!'"},
            {"section": "Drop", "bars": 16, "what": "vocal chop + pluck hook, 808_glide, air horn"},
            {"section": "Breakdown", "bars": 8, "what": "half time, chords, filtered chop"},
            {"section": "Build", "bars": 4, "what": "shorter roll, riser, 'hey!'"},
            {"section": "Drop 2", "bars": 16, "what": "the hook again with an octave-up chop"},
            {"section": "Outro", "bars": 4, "what": "drums and chop, the 808 out"},
        ],
        "mix": {
            "balance": "kick and 808 dominate; the chop and the pluck share the hook 2-4 LU "
                       "under the drums; air horn loud but short",
            "low_end": "808 mono; high-pass the chop, lead and stabs around 150-200 Hz",
            "loudness": "drop around -10 to -11 LUFS after add_master_chain, true peak under "
                        "-1 dBTP; the breakdown 4-6 LU under the drop",
            "top_end": TOP_END,
            "chop_top": CHOP_TOP,
            "contrast": CONTRAST,
        },
    },
    "french_house": {
        "aliases": ["french house", "french-house", "filter house", "filter-house",
                    "french touch", "disco house", "daft punk", "robot house",
                    "heavy drop", "french"],
        "tempo": 124, "tempo_range": [118, 128], "meter": "4/4", "swing_percent": 52,
        "keys": ["A minor", "E minor", "F# minor", "G minor", "D minor"],
        "progressions": [
            {"chords": "Am9 | Dm9 | Fmaj7 Em7 | Dm9", "feel": "keeps a deep house intro's chords, "
                                                          "heavier in the drop"},
            {"chords": "Em7 | Am7 | D | G", "feel": "filtered disco loop, bright and looping"},
            {"chords": "F#m | D | A | E", "feel": "big, anthemic, major lift"},
            {"chords": "Gm | Gm | Eb | F", "feel": "dark, driving riff territory"},
        ],
        "roles": {
            "drums": "french_kit", "bass": "saw_bass", "stabs": "saw_stabs",
            "lead": "robot_lead", "keys": "keys", "pad": "pad", "noise": "fx",
            "pitch_riser": "pitch_riser", "vocoder_carrier": "vocoder_carrier",
        },
        "parts": {
            "drums": {"tool": "insert_drum_pattern",
                      "styles": {"groove": "french_house", "breakdown": "french_house_break",
                                 "build": "snare_roll", "drop": "french_house"},
                      "tip": "the build is snare_roll (8ths -> 16ths -> 32nds, no kick, last "
                             "beat empty); put 'impact' (57) and 'crash' (49) on the one of "
                             "the drop and 'reverse_crash' (55) 4 beats before it; add_compressor "
                             "punch on the drums"},
            "bass": {"tool": "insert_bassline", "style": "french_riff", "octave": 1,
                     "setup": "create_midi_track with the Calf Monosynth and no preset, then "
                              "set_plugin_parameter plugin 0 for each FRENCH_BASS value "
                              "(sound_setup.bass), then add_drive amount=heavy distort=true",
                     "tip": "mono, saturated, the filter envelope bites; automate its Cutoff "
                            "(write_automation plugin) across the drop for movement"},
            "stabs": {"tool": "insert_chords", "rhythm": "chop", "gate": 0.8,
                      "tip": "thick detuned saw (zyn Hard Saw); 'anthem' rhythm for the "
                             "second half; Calf Phaser on it, slow Mod rate (0.1-0.3 Hz)"},
            "lead": {"tool": "insert_midi_notes",
                     "tip": "a short robot/talkbox line in the second half of the drop "
                            "(zyn Voiced Saw, folded to mono with Stereo Balance)"},
            "vocoder": {"tool": "add_vocoder",
                        "setup": "a real robot vocal when Calf Vocoder is installed: "
                                 "create_midi_track with the vocoder_carrier pick (set "
                                 "sound_setup.vocoder_carrier on plugin 0), write the melody "
                                 "(one note per syllable, legato), render_robot_voice(text, "
                                 "follow_track=<carrier>), then add_vocoder(track_id=<carrier>, "
                                 "modulator_id=<voice track>)",
                        "tip": "short phrases of 2-8 syllables, spelled as they sound; "
                               "character robot for clear words, choir for a pad"},
        },
        "sound_setup": {"bass": "FRENCH_BASS", "vocoder_carrier": "VOCODER_CARRIER"},
        "movement": [
            "create_bus 'Music' with every melodic track (bass, stabs, keys, lead, pad); the "
            "drums and the riser stay out of it",
            "build: add_filter_sweep on Music, lowpass, resonance 3-5, closing from 18 kHz to "
            "~300 Hz over the build (curve exponential), then open (one sweep back to 18 kHz "
            "in 0.05 beats) exactly on the drop",
            "the vacuum: write_automation gain on Music to about -30 dB for the last beat of "
            "the build, back to 0 dB on the one; the roll stops a beat early too",
            "add_riser: noise swell + a saw gliding up two octaves, cut on the one",
            "drop: add_sidechain_pump on Music, kick_track_id = Drums, depth 10-14 dB, release "
            "~0.7 beats (the French house pump), add_drive gritty on Music, add_compressor "
            "glue on Music",
            "keep 16 drop bars moving: slow filter moves on Music (e.g. 18 kHz -> 2.5 kHz -> "
            "18 kHz over 8 bars), a phaser on the stabs, a variation at bar 9 (lead or a "
            "higher riff)",
            "add_master_chain: glue + true-peak limiter, drive_db so the drop is the loudest "
            "section; measure LUFS per section from the export",
        ],
        "arrangement": [
            {"section": "Intro", "bars": 16, "what": "drums building, keys filtered"},
            {"section": "Groove", "bars": 16, "what": "full groove, rolling bass, stabs"},
            {"section": "Breakdown", "bars": 8, "what": "no kick, pad/keys, Music filter "
                                                       "closing, 4-6 LU under the groove"},
            {"section": "Build", "bars": 8, "what": "snare_roll, riser, the drop's riff heard "
                                                   "through the closing filter, a beat of vacuum"},
            {"section": "Drop", "bars": 16, "what": "everything opens at once: impact + crash, "
                                                  "gritty saw riff, saw chops, pump; bar 9 "
                                                  "adds the robot lead; 2-3 LU over the groove"},
            {"section": "Outro", "bars": 16, "what": "strip back to drums and keys"},
        ],
        "mix": {
            "balance": "kick and bass dominate; stabs 3-5 LU under the bass; the drop loudest "
                       "(+2-3 LU over the groove), the breakdown 4-6 LU under it",
            "low_end": "one mono bass (Stereo Balance 'Channel Assignment' = 4 on the bass); "
                       "high-pass the stabs and lead around 150 Hz (Calf Filter highpass)",
            "loudness": "drop around -10 to -12 LUFS after add_master_chain, true peak "
                        "under -1 dBTP; measure, don't guess",
            "top_end": TOP_END,
        },
    },
    # Afro house (2026-11-03): the Keinemusic / Rampa / &ME / Adam Port
    # territory. Inspired by, never copied: Stem's own patterns, Hydrogen's
    # GPL hand drums and Stem's own formant voice for the chant.
    "afro_house": {
        "aliases": ["afro house", "afro-house", "afrohouse", "afro deep house",
                    "keinemusic", "organic house", "afro tech", "tribal house"],
        "tempo": 121, "tempo_range": [118, 124], "meter": "4/4", "swing_percent": 57,
        "keys": ["F minor", "A minor", "D minor", "G minor", "C minor"],
        "progressions": [
            {"chords": "Fm9 | Fm9 | Dbmaj7 | Eb6", "feel": "hypnotic: one minor chord that "
                                                         "lifts for two bars"},
            {"chords": "Am9 | Am9", "feel": "a single-chord trance: all the movement is in "
                                          "the drums and the filter"},
            {"chords": "Dm9 | Bbmaj7 | Gm9 | A7sus4", "feel": "warm, cinematic, a turn at the end"},
            {"chords": "Gm9 | Ebmaj7", "feel": "late-night two-chord sway"},
        ],
        "roles": {
            "drums": "afro_kit", "bass": "bass", "mallet": "mallet", "pad": "pad",
            "riser": "fx",
        },
        "parts": {
            "drums": {"tool": "insert_drum_pattern",
                      "styles": {"intro": "afro_house_minimal", "groove": "afro_house",
                                 "peak": "afro_house_tribal", "breakdown": "afro_house_break",
                                 "outro": "afro_house_minimal"},
                      "tip": "split the kit over tracks so each part can move on its own: "
                             "parts=['kick'] on a Kick track (tight, no humanize), the hand "
                             "drums (congas, bongos, toms, bells) on a Perc track, shaker / "
                             "hat / rim / clap on a Tops track; swing 57-58 on the 16ths, "
                             "never on the kick; the congas call on odd bars and the bongos "
                             "answer on even bars (phrasing does it)"},
            "bass": {"tool": "insert_bassline", "style": "afro_roll", "octave": 1,
                     "tip": "a round sub that rolls around the kick, never on it; pump it "
                            "4-6 dB from the Kick track; fold it to mono"},
            "mallet": {"tool": "insert_midi_notes",
                       "tip": "the hook is a short marimba / log drum motif (2 bars, 5-7 notes "
                              "of the minor pentatonic, syncopated, repeating): write it with "
                              "insert_midi_notes, answer it an octave up every 4th bar, and "
                              "give it a dotted-8th delay"},
            "pad": {"tool": "insert_chords", "rhythm": "sustain",
                    "tip": "warm, low and filtered: it is the bed, not the lead; open the "
                           "filter slowly over 16 bars, close it in the breakdown"},
            "chant": {"tool": "render_vocal_chop",
                      "tip": "a low, chanted hook: voice male, layers 3-4 (a group), gate "
                             "0.9, scoop 1, sung on the minor pentatonic around the tonic, "
                             "call phrases with space after them; a reverb and delay send "
                             "make it a room of voices. render_robot_voice whispers an "
                             "answer if you want words"},
        },
        "movement": [
            "add_sidechain_pump on bass and pad from the Kick track, depth 4-6 dB, "
            "release ~0.5 beats: the sub ducks under every kick",
            "long filter sweeps instead of drops: the pad and the mallet open over 16 bars "
            "(add_filter_sweep, curve ease_in), the music bus closes to ~500 Hz in the "
            "breakdown and opens over the 8-bar build",
            "breakdown: only the chant, the pad and the shaker (afro_house_break with "
            "parts=['shaker']); the kick and bass come back together on the one",
            "tension and release, not an EDM drop: the build is the percussion returning "
            "layer by layer (shaker, congas, toms, then the kick), a soft noise swell, "
            "no snare roll and no silent beat",
            "one shared reverb (Dragonfly Room, Decay ~2.5 s) and a dotted-8th delay bus: "
            "add_send chant (-8 dB reverb, -12 dB delay), mallet (-10 / -14), congas (-18); "
            "kick and bass get no send",
            "write_automation throws: the delay send on the chant up to 0 dB on the last "
            "word of a phrase",
        ],
        "arrangement": [
            {"section": "Intro", "bars": 16, "what": "kick + shaker + rim, congas join at "
                                                    "bar 9, the mallet teases filtered"},
            {"section": "Groove", "bars": 16, "what": "full afro_house drums, rolling sub, "
                                                     "mallet hook, pad low"},
            {"section": "Groove 2", "bars": 16, "what": "the chant enters, call and response "
                                                       "with the congas"},
            {"section": "Breakdown", "bars": 16, "what": "chant + pad + shaker only, the pad "
                                                        "swells"},
            {"section": "Build", "bars": 8, "what": "percussion returns layer by layer, filter "
                                                   "opening, noise swell"},
            {"section": "Peak", "bars": 24, "what": "afro_house_tribal, everything back, the "
                                                   "mallet answers an octave up"},
            {"section": "Outro", "bars": 8, "what": "strip back to kick, shaker and rim"},
        ],
        "mix": {
            "balance": "kick and sub lead; the hand drums 3-6 LU under the kick, panned "
                       "apart (congas left, bongos right, toms spread); the chant sits in "
                       "the reverb, never on top; hats and shaker never the loudest "
                       "thing above 5 kHz",
            "low_end": "the sub alone under 120 Hz and mono; the djembe bass and the "
                       "dununba share 80-150 Hz with the kick, so high-pass the perc track "
                       "at ~90 Hz if the kick blurs",
            "loudness": "groove around -12 to -13 LUFS, the breakdown 4-6 LU under, true "
                        "peak under -1 dBTP; measure, don't guess",
        },
    },
    "deep_house": {
        "aliases": ["deep house", "deep-house", "deephouse", "house", "lofi house",
                    "lo-fi house", "soulful house"],
        "tempo": 122, "tempo_range": [118, 125], "meter": "4/4", "swing_percent": 56,
        "keys": ["A minor", "F minor", "D minor", "C minor", "Eb minor"],
        "progressions": [
            {"chords": "Am9 | Dm9", "feel": "the classic two-chord deep house vamp"},
            {"chords": "Fmaj7 | Em7 | Dm9 | Dm9", "feel": "falling, wistful"},
            {"chords": "Cm9 | Fm9 | Abmaj7 | G7#9", "feel": "dark, jazzy, tension at the end"},
            {"chords": "Dm11 | Gm9 | Cmaj9 | Fmaj7#11", "feel": "warm, open, a ii-V-I glow"},
            {"chords": "Ebm9 | Abm9", "feel": "late-night minor vamp"},
        ],
        "roles": {
            "drums": "house_drums", "bass": "bass", "keys": "keys",
            "organ": "organ", "pad": "pad", "riser": "fx",
        },
        "parts": {
            "drums": {"tool": "insert_drum_pattern",
                      "styles": {"intro": "deep_house_minimal", "groove": "deep_house",
                                 "second_groove": "deep_house_shuffle",
                                 "breakdown": "deep_house_break", "build": "house_build"},
                      "tip": "keep the kick tight (no timing humanize on 36); phrasing "
                             "varies the bars for you; parts=['kick','shaker'] then the "
                             "full groove makes an intro that builds"},
            "bass": {"tool": "insert_bassline", "style": "deep_house", "octave": 1,
                     "tip": "chords= the same symbols as the keys; sub register (G1-F#2); "
                            "pump it 5-7 dB from the kick track"},
            "keys": {"tool": "insert_chords", "rhythm": "stabs", "push": True,
                     "tip": "rhythm 'offbeat' or 'deep' for variety in the second groove; "
                            "a low-pass filter sweep opening over 8-16 bars"},
            "organ": {"tool": "insert_chords", "rhythm": "offbeat", "gate": 0.6,
                      "tip": "short off-beat organ stabs over the groove; voiced from 55 up"},
            "pad": {"tool": "insert_chords", "rhythm": "sustain",
                    "tip": "breakdown and outro; filter it down then open into the drop"},
        },
        "movement": [
            "add_sidechain_pump on bass, keys and pad, kick_track_id = the drums, "
            "depth 5-8 dB, release ~0.6 beats",
            "add_filter_sweep on keys: open from ~300 Hz to 18 kHz over the intro",
            "breakdown: drums to deep_house_break (no kick), pad on, keys filter closes "
            "to ~400 Hz with resonance ~2, then opens over the build (curve ease_in)",
            "build: house_build clap roll for 4 bars, riser (noise + high-pass sweep up), "
            "the last beat empty, then everything back on the 1",
            "one shared reverb: create_bus 'Reverb' (no tracks), add_effect Dragonfly Room "
            "Reverb on it fully wet (Decay 1.5-2.5 s, Low Cut 150), then add_send keys "
            "(-12 dB), pad and riser (-8 dB), clap (-18 dB); kick and bass get no send; a synced "
            "delay (ACE Delay, Sync BPM on, Divisor 3 for dotted 8ths) on the organ",
        ],
        "arrangement": [
            {"section": "Intro", "bars": 16, "what": "kick + shaker 8 bars, then full drums; "
                                                    "keys enter filtered at bar 9"},
            {"section": "Groove", "bars": 16, "what": "drums, bass, keys stabs (filter open), pump"},
            {"section": "Breakdown", "bars": 12, "what": "no kick: break drums, pad, keys "
                                                       "filtered down, bass held sub or out"},
            {"section": "Build", "bars": 4, "what": "clap roll, riser, filter opening, last beat empty"},
            {"section": "Drop", "bars": 16, "what": "everything back + an extra layer (organ "
                                                  "stabs, shuffle drums)"},
            {"section": "Outro", "bars": 16, "what": "strip back to drums, keys filter closes"},
        ],
        "mix": {
            "balance": "kick and bass lead (bass 0-3 LU under the drums), keys 4-6 LU under, "
                       "hats never the loudest thing above 5 kHz",
            "low_end": "one bass in the sub register; pads and keys stay above ~150 Hz "
                       "(rootless voicings from D3 up); fold the bass to mono: "
                       "set_plugin_parameter Stereo Balance Control 'Channel Assignment' = 4 "
                       "(the pump's plugin; measured: zyn's analog bass is 0.91 correlated "
                       "below 150 Hz, mono after)",
        },
    },
}


def find_style(name: str) -> Optional[str]:
    key = name.strip().lower().replace("-", " ").replace("_", " ")
    for k, v in STYLES.items():
        if key == k.replace("_", " ") or key in v["aliases"]:
            return k
    for k, v in STYLES.items():
        if any(a in key for a in v["aliases"]) or k.replace("_", " ") in key:
            return k
    return None


def guide(style: str, instruments: list, effects: list) -> dict:
    k = find_style(style)
    if k is None:
        return {"error": f"no playbook for {style!r}; known: "
                         + ", ".join(s.replace("_", " ") for s in STYLES)}
    s = STYLES[k]
    installed = {}
    for i in instruments:
        installed[i.get("id")] = set(i.get("presets") or [])
    picks, missing = {}, []
    for part, role in s["roles"].items():
        choice = None
        for iid, preset, why in sounds.ROLE_PICKS.get(role, []):
            if iid in installed and (preset is None or preset in installed[iid]):
                choice = {"instrument_id": iid, "preset": preset, "why": why}
                off = sounds.sounding_offset(iid, preset)
                if off:
                    choice["sounding_octaves"] = off // 12
                setup = sounds.PRESET_SETUPS.get((iid, preset))
                if setup:
                    choice["set_parameters"] = dict(setup)
                    choice["why"] += ("; set these with set_plugin_parameter (plugin 0) after "
                                      "creating the track: " + ", ".join(
                                          f"{k} {v}" for k, v in setup.items()))
                break
        if choice:
            picks[part] = choice
        else:
            missing.append(part)
    eff_names = {e.get("name"): e.get("id") for e in effects}
    fx = {n: eff_names[n] for n in ("Calf Filter", "Stereo Balance Control",
                                     "Dragonfly Room Reverb", "ACE Delay", "Calf Saturator",
                                     "ZynDistortion", "Calf Phaser",
                                     "x42-dpl - Digital Peak Limiter Stereo",
                                     "ACE Compressor (stereo)", "Calf Vocoder") if n in eff_names}
    out = {"style": k, "tempo": s["tempo"], "tempo_range": s["tempo_range"],
           "meter": s["meter"], "swing_percent": s["swing_percent"], "keys": s["keys"],
           "progressions": s["progressions"], "instruments": picks, "parts": s["parts"],
           "movement": s["movement"], "arrangement": s["arrangement"], "mix": s["mix"],
           "effects_installed": fx}
    if s.get("sound_setup"):
        out["sound_setup"] = {k: dict(getattr(sounds, v)) for k, v in s["sound_setup"].items()}
    if missing:
        out["missing"] = missing
        out["install_hint"] = ("For the full sound on Debian/Ubuntu: apt install "
                               "zynaddsubfx-lv2 setbfree mda-lv2 drumkv1-lv2 hydrogen-drumkits "
                               "calf-plugins x42-plugins dragonfly-reverb-lv2, then "
                               "`python -m stem.kits install` and restart Ardour")
    if not fx.get("Calf Filter") or not fx.get("Stereo Balance Control"):
        out.setdefault("install_hint", "apt install calf-plugins x42-plugins for filter "
                                       "sweeps and sidechain pump, then restart Ardour")
    return out


def missing_parts_message(guide, parts):
    """A replay script needs certain parts of a style guide (``drums``, ``bass``...).
    When the guide could not pick an instrument for some of them (``missing``),
    return one plain sentence naming them and the guide's install hint, so the
    script stops there instead of dying on a KeyError a page later (2026-10-29:
    the deep house replay in a fresh Ardour without Stem's kits). None when all
    are there."""
    have = guide.get("instruments") or {}
    gone = [p for p in parts if p not in have]
    if not gone:
        return None
    hint = guide.get("install_hint") or "install the LV2s in LIVE_ARDOUR.md and restart Ardour"
    return (f"the {guide.get('style', 'style')} guide found no instrument for "
            f"{', '.join(gone)}. {hint}")
