"""Diplo vibe: a moombahton track made entirely with Stem tool calls
(2026-10-23). Inspired by the Major Lazer / Jack U / Mad Decent sound, not
copied: no melodies, lyrics or samples from anyone; the drums are Hydrogen's
GPL samples plus Stem's own synthesized toms and air horn, the vocal chop and
the "hey!" are Stem's own formant voice.

Run against a live Ardour 8.12 or 9.8 session with the Stem bridge loaded,
the Debian LV2s from LIVE_ARDOUR.md and `python -m stem.kits install`:

    python examples/diplo_vibe_track.py

104 bpm, G minor (Gm | Eb | Bb | F), 68 bars:
Intro 8 (shaker, hats, dembow creeping in, filtered chords, a chop teaser),
Verse 8 (the moombahton groove, 808 sub, the pluck hook alone),
Build 4 (snare roll, riser, filter closing, "hey!", a half beat of air),
Drop 16 (air horn, the vocal chop + pluck hook, 808 slides, tom fills),
Breakdown 8 (half time, pad chords, a filtered chop),
Build 4, Drop 2 16 (the hook plus a high chop an octave up), Outro 4.
"""
import json

from stem.agent.loop import ToolContext
from stem.bridge.ardour import ArdourBridge
from stem.bridge.install import install_bridge_impl
from stem.styles import missing_parts_message
from stem.tools import registry

install_bridge_impl()  # this version of the bridge, in ~/.stem
ctx = ToolContext(bridge=ArdourBridge(rpc_timeout=20))
CALLS = []
ERRORS = []  # (tool, error) for every call that failed


def S(tool, **kw):
    r = registry.execute(tool, kw, ctx)
    CALLS.append(tool)
    if isinstance(r, dict) and r.get("error"):
        ERRORS.append((tool, r["error"]))
        print("ERROR", tool, kw, r["error"], flush=True)
    return r


BPM = 104
PROG = "Gm | Eb | Bb | F"
INTRO, VERSE, BUILD1, DROP1, BREAK, BUILD2, DROP2, OUTRO, END = 0, 32, 64, 80, 144, 176, 192, 256, 272
# section contrast (2026-11-03): limiter drive (dB) before and in the drops, the verse's music bus
PRE_DROP_DRIVE, DROP_DRIVE, VERSE_MUSIC_DB = 2.0, 10.2, -2.0

# ---- the playbook
g = S("get_style_guide", style="diplo")
I = g["instruments"]
why = missing_parts_message(g, ("drums", "bass", "lead", "stabs", "pad", "noise", "pitch_riser"))
if why:
    raise SystemExit(why)
print("guide:", g["style"], g["tempo"], json.dumps(I)[:900], "missing:", g.get("missing"), flush=True)
S("set_tempo", bpm=BPM)

# ---- tracks
S("create_midi_track", name="Drums", instrument_id=I["drums"]["instrument_id"], preset=I["drums"]["preset"])
S("create_midi_track", name="808", instrument_id=I["bass"]["instrument_id"], preset=I["bass"]["preset"])
S("create_midi_track", name="Lead", instrument_id=I["lead"]["instrument_id"], preset=I["lead"]["preset"])
S("create_midi_track", name="Stabs", instrument_id=I["stabs"]["instrument_id"], preset=I["stabs"]["preset"])
S("create_midi_track", name="Pad", instrument_id=I["pad"]["instrument_id"], preset=I["pad"]["preset"])
S("create_midi_track", name="Riser", instrument_id=I["noise"]["instrument_id"], preset=I["noise"]["preset"])
S("create_midi_track", name="Glide", instrument_id=I["pitch_riser"]["instrument_id"], preset=I["pitch_riser"]["preset"])
for p, v in g["sound_setup"]["bass"].items():          # BASS_808
    S("set_plugin_parameter", track_id="808", plugin=0, parameter=p, value=v)
for p, v in g["sound_setup"]["lead"].items():          # PLUCK_LEAD
    S("set_plugin_parameter", track_id="Lead", plugin=0, parameter=p, value=v)
for p, v in {"Osc1 Wave": 0, "Osc2 Wave": 0, "O1<>2 Detune": 22, "Filter": 1, "Cutoff": 700,
             "Resonance": 2.5, "Env->Cutoff": 0, "Volume": 0.45}.items():
    S("set_plugin_parameter", track_id="Glide", plugin=0, parameter=p, value=v)

# ---- drums
S("insert_drum_pattern", track_id="Drums", style="moombahton", bars=4, start_beat=INTRO, seed=1,
  parts=["shaker", "hat", "rim", "conga_hi"])
S("insert_drum_pattern", track_id="Drums", style="dembow", bars=4, start_beat=16, seed=2,
  parts=["snare", "hat"], velocity_scale=0.8)
S("insert_drum_pattern", track_id="Drums", style="moombahton", bars=4, start_beat=16, seed=3,
  parts=["shaker", "conga_hi", "tom_mid", "tom_lo"])
S("insert_drum_pattern", track_id="Drums", style="moombahton", bars=8, start_beat=VERSE, seed=4)
S("insert_drum_pattern", track_id="Drums", style="snare_roll", bars=4, start_beat=BUILD1, velocity_scale=0.75)
S("insert_drum_pattern", track_id="Drums", style="moombahton", bars=16, start_beat=DROP1, seed=5)
S("insert_drum_pattern", track_id="Drums", style="moombahton_break", bars=8, start_beat=BREAK, seed=6)
S("insert_drum_pattern", track_id="Drums", style="snare_roll", bars=4, start_beat=BUILD2, velocity_scale=0.8)
S("insert_drum_pattern", track_id="Drums", style="moombahton", bars=16, start_beat=DROP2, seed=7)
S("insert_drum_pattern", track_id="Drums", style="dembow", bars=4, start_beat=OUTRO, seed=8, parts=["kick", "snare"])


def hits(*spec):
    return [{"pitch": p, "start_beat": b, "length_beats": l, "velocity": v, "channel": 9}
            for p, b, l, v in spec]


AIR, AIR_S, IMPACT, CRASH, REV = 58, 59, 57, 49, 55
for drop in (DROP1, DROP2):
    S("insert_midi_notes", track_id="Drums", notes=hits(
        (REV, drop - 4, 4, 104), (IMPACT, drop, 2, 118), (CRASH, drop, 2, 108),
        (AIR_S, drop, 0.25, 112), (AIR_S, drop + 0.5, 0.25, 112), (AIR, drop + 1, 1, 116),
        (CRASH, drop + 32, 2, 96), (AIR_S, drop + 31, 0.25, 100), (AIR_S, drop + 31.5, 0.25, 104),
        (AIR, drop + 32, 1, 110)))
S("insert_midi_notes", track_id="Drums", notes=hits((CRASH, VERSE, 2, 90), (CRASH, BREAK, 2, 84)))

# ---- 808: dembow-locked roots in the verse, slides in the drops
S("insert_bassline", track_id="808", chords=PROG, style="808_sub", octave=1, repeat_to_bars=8, start_beat=VERSE)
S("insert_bassline", track_id="808", chords=PROG, style="808_glide", octave=1, repeat_to_bars=16, start_beat=DROP1)
S("insert_bassline", track_id="808", chords="Eb | Bb | F | Gm", style="sub", octave=1, repeat_to_bars=4,
  start_beat=BREAK + 16)
S("insert_bassline", track_id="808", chords=PROG, style="808_glide", octave=1, repeat_to_bars=16, start_beat=DROP2)

# ---- the hook: a 2-bar call and its answer, G minor pentatonic, lots of space
CALL = [(62, 0.0, 0.25), (62, 0.5, 0.25), (65, 0.75, 0.5), (62, 1.5, 0.5), (60, 2.5, 0.25),
        (58, 3.0, 0.5), (55, 4.0, 0.25), (58, 4.5, 0.25), (60, 4.75, 0.5), (58, 5.5, 0.75)]
ANSWER = CALL[:6] + [(60, 4.0, 0.25), (60, 4.5, 0.25), (62, 4.75, 0.5), (65, 5.5, 1.0)]


def hook(start, bars, vel=104):
    out = []
    for k in range(bars // 4):
        for half, phrase in ((0, CALL), (8, ANSWER)):
            for p, st, ln in phrase:
                out.append({"pitch": p, "start_beat": start + k * 16 + half + st,
                            "length_beats": ln, "velocity": vel + (8 if st in (0.0, 4.0) else 0)})
    return out


S("insert_midi_notes", track_id="Lead", notes=hook(VERSE, 8, 88) + hook(DROP1, 16) + hook(DROP2, 16))
S("insert_midi_notes", track_id="Lead", notes=hook(OUTRO, 4, 84))

# ---- the vocal chop: Stem's own voice sings the hook an octave up
SYL = "oh ay oh ya ay oh  ay oh ya oh"
chop1 = S("render_vocal_chop", text=SYL, follow_track="Lead", start_beat=DROP1, end_beat=BREAK,
          transpose=12, layers=2, name="Chop")
chop2 = S("render_vocal_chop", text=SYL, follow_track="Lead", start_beat=DROP2, end_beat=OUTRO,
          transpose=12, layers=2, name="Chop B")
# drop 2's extra layer: the same hook, an octave higher still, a lighter voice
chop3 = S("render_vocal_chop", text="ee ay ee ya ay ee", follow_track="Lead", start_beat=DROP2 + 16,
          end_beat=OUTRO, transpose=24, voice="child", layers=2, gate=0.7, name="Chop High")
# teasers: the chop's first phrase in the intro and the breakdown (filtered by the bus)
tease = [{"beat": INTRO + 24 + st, "beats": ln, "pitch": p + 12} for p, st, ln in CALL]
chop0 = S("render_vocal_chop", text=SYL, notes=tease, layers=2, name="Chop Tease")
tease2 = [{"beat": BREAK + o + st, "beats": ln, "pitch": p + 12} for o in (8, 24) for p, st, ln in CALL]
chopb = S("render_vocal_chop", text=SYL, notes=tease2, layers=2, name="Chop Break")
# the shout at the end of each build
hey1 = S("render_vocal_chop", text="hey", notes=[{"beat": DROP1 - 1, "beats": 0.6, "pitch": 62, "bend": -5}],
         voice="male", layers=5, breath=0.15, scoop=3, name="Hey")
hey2 = S("render_vocal_chop", text="hey", notes=[{"beat": DROP2 - 1, "beats": 0.6, "pitch": 62, "bend": -5}],
         voice="male", layers=5, breath=0.15, scoop=3, name="Hey 2")
CHOPS = [c["track_id"] for c in (chop0, chop1, chop2, chop3, chopb) if c.get("track_id")]
HEYS = [c["track_id"] for c in (hey1, hey2) if c.get("track_id")]

# ---- chords: off-beat skank stabs in the drops, a pad for intro and breakdown
S("insert_chords", track_id="Stabs", chords=PROG, rhythm="offbeat", repeat_to_bars=16, start_beat=DROP1,
  velocity=80, low=55, high=74, gate=0.45)
S("insert_chords", track_id="Stabs", chords=PROG, rhythm="offbeat", repeat_to_bars=16, start_beat=DROP2,
  velocity=84, low=55, high=74, gate=0.45)
S("insert_chords", track_id="Pad", chords=PROG, rhythm="sustain", repeat_to_bars=16, start_beat=INTRO,
  velocity=76, low=55, high=74)
S("insert_chords", track_id="Pad", chords="Eb | Bb | F | Gm", rhythm="sustain", repeat_to_bars=8, start_beat=BREAK,
  velocity=84, low=55, high=76)

# ---- risers into both drops
S("add_riser", track_id="Riser", start_beat=BUILD1, end_beat=DROP1 - 0.5, pitch_track_id="Glide", from_pitch=43,
  rise_semitones=24, from_db=-24, noise_db=2, pitch_db=-14)
S("add_riser", track_id="Riser", start_beat=BUILD2, end_beat=DROP2 - 0.5, pitch_track_id="Glide", from_pitch=43,
  rise_semitones=24, from_db=-24, noise_db=2, pitch_db=-14)

# ---- sound design
S("add_drive", track_id="808", amount="warm")
S("add_effect", track_id="808", effect_id="Stereo Balance Control")
S("set_plugin_parameter", track_id="808", plugin="Stereo Balance Control", parameter="Channel Assignment", value=4)
S("add_effect", track_id="Lead", effect_id="urn:ardour:a-delay")
S("set_plugin_parameter", track_id="Lead", plugin="ACE Delay", parameter="Sync BPM", value=1)
S("set_plugin_parameter", track_id="Lead", plugin="ACE Delay", parameter="Divisor", value=3)
S("set_plugin_parameter", track_id="Lead", plugin="ACE Delay", parameter="Dotted", value=1)
S("set_plugin_parameter", track_id="Lead", plugin="ACE Delay", parameter="Dry/Wet", value=18)
S("add_effect", track_id="Lead", effect_id="Calf Multi Chorus")
for t in CHOPS:
    S("add_effect", track_id=t, effect_id="Calf Filter")
    S("set_plugin_parameter", track_id=t, plugin="Calf Filter", parameter="Mode", value=4)       # 24 dB high-pass
    S("set_plugin_parameter", track_id=t, plugin="Calf Filter", parameter="Frequency", value=220)
    S("set_plugin_parameter", track_id=t, plugin="Calf Filter", parameter="Resonance", value=0.707)
    S("add_effect", track_id=t, effect_id="Dragonfly Plate Reverb")
for t in HEYS:
    S("add_effect", track_id=t, effect_id="Dragonfly Hall Reverb")
S("add_effect", track_id="Stabs", effect_id="Calf Filter")
S("set_plugin_parameter", track_id="Stabs", plugin="Calf Filter", parameter="Mode", value=4)
S("set_plugin_parameter", track_id="Stabs", plugin="Calf Filter", parameter="Frequency", value=250)
S("add_effect", track_id="Pad", effect_id="Dragonfly Hall Reverb")
S("add_effect", track_id="Riser", effect_id="Dragonfly Hall Reverb")
S("add_compressor", track_id="Drums", character="punch")

# ---- the music bus: hook, chops, chords; filtered through the builds
S("create_bus", name="Music", tracks=["Lead", "Stabs", "Pad"] + CHOPS)
S("add_filter_sweep", track_id="Music", kind="lowpass", resonance=2.5, sweeps=[
    {"start_beat": INTRO, "end_beat": VERSE - 0.05, "from_hz": 500, "to_hz": 4000},
    {"start_beat": VERSE - 0.05, "end_beat": VERSE, "from_hz": 4000, "to_hz": 18000},
    {"start_beat": BUILD1, "end_beat": DROP1 - 0.1, "from_hz": 18000, "to_hz": 400},
    {"start_beat": DROP1 - 0.05, "end_beat": DROP1, "from_hz": 400, "to_hz": 18000},
    {"start_beat": BREAK, "end_beat": BREAK + 0.1, "from_hz": 18000, "to_hz": 1500},
    {"start_beat": BREAK + 0.1, "end_beat": BUILD2, "from_hz": 1500, "to_hz": 6000},
    {"start_beat": BUILD2, "end_beat": DROP2 - 0.1, "from_hz": 6000, "to_hz": 400},
    {"start_beat": DROP2 - 0.05, "end_beat": DROP2, "from_hz": 400, "to_hz": 18000}])
S("add_compressor", track_id="Music", character="glue")
for a, b in ((VERSE, BUILD1), (DROP1, BREAK), (DROP2, OUTRO)):
    S("add_sidechain_pump", track_id="Music", kick_track_id="Drums", start_beat=a, end_beat=b, depth_db=5,
      release_beats=0.45)
    S("add_sidechain_pump", track_id="808", kick_track_id="Drums", start_beat=a, end_beat=b, depth_db=3,
      release_beats=0.25)
# a half beat of air before each drop
# and the verse's music 2 dB down (VERSE_MUSIC_DB), so the hook and chords grow into the drop
S("write_automation", track_id="Music", parameter="gain", points=[
    {"beat": VERSE - 0.02, "value": 0}, {"beat": VERSE, "value": VERSE_MUSIC_DB},
    {"beat": BUILD1 - 0.02, "value": VERSE_MUSIC_DB}, {"beat": BUILD1, "value": 0},
    {"beat": DROP1 - 0.52, "value": 0}, {"beat": DROP1 - 0.5, "value": -40}, {"beat": DROP1 - 0.02, "value": -40},
    {"beat": DROP1, "value": 0}, {"beat": DROP2 - 0.52, "value": 0}, {"beat": DROP2 - 0.5, "value": -40},
    {"beat": DROP2 - 0.02, "value": -40}, {"beat": DROP2, "value": 0}])

# ---- balance (first pass, refined from measured exports)
for t, db in {"808": -8, "Lead": 4, "Stabs": -9, "Pad": -14, "Drums": -5}.items():
    S("set_track_gain", track_id=t, gain_db=db)
for t, db in zip(CHOPS, (-9, -7.5, -7.5, -12, -10)):
    S("set_track_gain", track_id=t, gain_db=db)
for t in HEYS:
    S("set_track_gain", track_id=t, gain_db=-6)

# the air shelf (on by default since 2026-10-24) and a -2.5 ceiling. Contrast (2026-11-03):
# the drops get DROP_DRIVE dB of limiter drive, the intro and verse only PRE_DROP_DRIVE, and
# the build ramps from there back up to 5. At 5 dB everywhere before the drop the verse sat
# only 1.8 LU under the drop; measured on 9.8, drive 2 plus the verse's music 2 dB down puts
# the verse 3.8 LU under while the drop keeps its loudness, top end and peak.
S("add_master_chain", drive_db=4.0)
S("write_automation", track_id="Master", parameter="plugin", plugin="x42-dpl - Digital Peak Limiter Stereo",
  plugin_parameter="Input Gain", points=[
      {"beat": 0, "value": PRE_DROP_DRIVE}, {"beat": BUILD1, "value": PRE_DROP_DRIVE},
      {"beat": DROP1 - 0.05, "value": 5}, {"beat": DROP1, "value": DROP_DRIVE},
      {"beat": BREAK - 0.05, "value": DROP_DRIVE}, {"beat": BREAK, "value": 3.5}, {"beat": BUILD2, "value": 5},
      {"beat": DROP2 - 0.05, "value": 5}, {"beat": DROP2, "value": DROP_DRIVE},
      {"beat": OUTRO - 0.05, "value": DROP_DRIVE}, {"beat": OUTRO, "value": 5}])
S("write_automation", track_id="Master", parameter="gain", points=[
    {"beat": END - 6, "value": 0}, {"beat": END, "value": -14}, {"beat": END + 2, "value": -90}])
for name, beat in (("Intro", INTRO), ("Verse", VERSE), ("Build", BUILD1), ("Drop", DROP1),
                   ("Breakdown", BREAK), ("Build 2", BUILD2), ("Drop 2", DROP2), ("Outro", OUTRO)):
    S("add_marker", name=name, beat=beat)
print(len(CALLS), "tool calls,", len(ERRORS), "errors", flush=True)
if ERRORS:
    print("failed:", ", ".join(sorted({t for t, _ in ERRORS})), flush=True)
    if __name__ == "__main__":
        raise SystemExit(1)  # a replay with errors is not a clean render
