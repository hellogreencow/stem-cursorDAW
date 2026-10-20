"""The deep house proof track (2026-10-20), as the Stem tool calls that made it.

Run against a live Ardour 9.8 session with the Stem bridge loaded
(LIVE_ARDOUR.md "Deep house"):

    python examples/deep_house_track.py

122 bpm, A minor, 80 bars: Intro 16, Groove 16, Breakdown 12, Build 4,
Drop 16, Outro 16. Every musical decision goes through a tool (no raw MIDI
except the crash cymbals and the riser's two held notes). The gains at the
end came from measuring solo exports of the first pass; the bass is folded
to mono with the pump's balance plugin. Export and mastering are outside
Stem (Ardour export, then ffmpeg to -13 LUFS).
"""
import json

from stem.agent.loop import ToolContext
from stem.bridge.ardour import ArdourBridge
from stem.tools import registry

ctx = ToolContext(bridge=ArdourBridge(rpc_timeout=20))
CALLS = []


def S(tool, **kw):
    r = registry.execute(tool, kw, ctx)
    CALLS.append(tool)
    if isinstance(r, dict) and r.get("error"):
        print("!!", tool, json.dumps(kw)[:200], "->", r["error"][:300])
    return r


BPM = 122


def sec(beat):
    return beat * 60.0 / BPM

# ---- the playbook and the palette
g = S("get_style_guide", style="deep house")
print("guide instruments:", json.dumps(g.get("instruments"))[:900], "missing:", g.get("missing"), flush=True)
S("list_instruments", query="bass")
S("list_effects")
S("set_tempo", bpm=BPM)

I = g["instruments"]
S("create_midi_track", name="Drums", instrument_id=I["drums"]["instrument_id"], preset=I["drums"]["preset"])
S("create_midi_track", name="Bass", instrument_id=I["bass"]["instrument_id"], preset=I["bass"]["preset"])
S("create_midi_track", name="Keys", instrument_id=I["keys"]["instrument_id"], preset=I["keys"]["preset"])
S("create_midi_track", name="Organ", instrument_id=I["organ"]["instrument_id"], preset=I["organ"]["preset"])
S("create_midi_track", name="Pad", instrument_id=I["pad"]["instrument_id"], preset=I["pad"]["preset"])
S("create_midi_track", name="Riser", instrument_id=I["riser"]["instrument_id"], preset=I["riser"]["preset"])

# ---- drums, section by section
S("insert_drum_pattern", track_id="Drums", style="deep_house_minimal", bars=8, start_beat=0, seed=1)
S("insert_drum_pattern", track_id="Drums", style="deep_house", bars=8, start_beat=32, seed=2)
S("insert_drum_pattern", track_id="Drums", style="deep_house", bars=16, start_beat=64, seed=3)
S("humanize", track_id="Drums", start_beat=64, end_beat=128, timing_beats=0.012, velocity=4, seed=7, lock_pitches=[35, 36])
S("insert_drum_pattern", track_id="Drums", style="deep_house_break", bars=12, start_beat=128, seed=4)
S("insert_drum_pattern", track_id="Drums", style="house_build", bars=4, start_beat=176, seed=5)
S("insert_drum_pattern", track_id="Drums", style="deep_house_shuffle", bars=16, start_beat=192, seed=6)
S("insert_midi_notes", track_id="Drums", notes=[{"pitch": 49, "start_beat": 192, "length_beats": 2, "velocity": 96, "channel": 9},
                                                 {"pitch": 49, "start_beat": 256, "length_beats": 2, "velocity": 80, "channel": 9}])
S("insert_drum_pattern", track_id="Drums", style="deep_house", bars=8, start_beat=256, seed=8)
S("insert_drum_pattern", track_id="Drums", style="deep_house_minimal", bars=8, start_beat=288, seed=9)

# ---- keys: stabs that open up, close for the breakdown, open into the drop
S("insert_chords", track_id="Keys", chords="Am9 | Dm9", rhythm="stabs", push=True, repeat_to_bars=24, start_beat=32, velocity=84)
S("insert_chords", track_id="Keys", chords="Fmaj7 | Em7 | Dm9 | Am9", rhythm="deep", repeat_to_bars=12, start_beat=128, velocity=78)
S("insert_chords", track_id="Keys", chords="Dm9 | Dm9 | E7#9 | E7#9", rhythm="pulse8", repeat_to_bars=4, start_beat=176, velocity=80, gate=0.7)
S("insert_chords", track_id="Keys", chords="Am9 | Dm9 | Fmaj7 Em7 | Dm9", rhythm="stabs", push=True, repeat_to_bars=16, start_beat=192, velocity=88)
S("insert_chords", track_id="Keys", chords="Am9 | Dm9", rhythm="deep", repeat_to_bars=16, start_beat=256, velocity=76)
S("humanize", track_id="Keys", timing_beats=0.008, velocity=6, seed=11)

# ---- bass: rolling line locked to the kick
S("insert_bassline", track_id="Bass", chords="Am9 | Dm9", style="deep_house", octave=1, repeat_to_bars=16, start_beat=64)
S("insert_bassline", track_id="Bass", chords="Fmaj7 | Em7 | Dm9 | Am9", style="sub", octave=1, repeat_to_bars=8, start_beat=144)
S("insert_bassline", track_id="Bass", chords="Am9 | Dm9 | Fmaj7 Em7 | Dm9", style="deep_house", octave=1, repeat_to_bars=16, start_beat=192)
S("insert_bassline", track_id="Bass", chords="Am9 | Dm9", style="deep_house", octave=1, repeat_to_bars=8, start_beat=256)

# ---- the extra layer for the drop: organ chops on the off-beats
S("insert_chords", track_id="Organ", chords="Am9 | Dm9 | Fmaj7 Em7 | Dm9", rhythm="offbeat", gate=0.55, low=55, high=76, repeat_to_bars=16, start_beat=192, velocity=100)

# ---- pad and riser for the breakdown and build
S("insert_chords", track_id="Pad", chords="Fmaj7 | Em7 | Dm9 | Am9 | Fmaj7 | Em7 | Dm9 | Am9 | Fmaj7 | Em7 | Dm9 | Dm9 | Dm9 | Dm9 | E7#9 | E7#9", rhythm="sustain", start_beat=128, velocity=86, low=52, high=76)
S("insert_midi_notes", track_id="Riser", notes=[{"pitch": 57, "start_beat": 176, "length_beats": 16, "velocity": 100},
                                                 {"pitch": 64, "start_beat": 176, "length_beats": 16, "velocity": 100}])

# ---- movement
S("add_filter_sweep", track_id="Keys", kind="lowpass", resonance=1.6, sweeps=[
    {"start_beat": 32, "end_beat": 64, "from_hz": 300, "to_hz": 18000},
    {"start_beat": 128, "end_beat": 144, "from_hz": 18000, "to_hz": 450},
    {"start_beat": 176, "end_beat": 192, "from_hz": 450, "to_hz": 18000},
    {"start_beat": 256, "end_beat": 320, "from_hz": 18000, "to_hz": 600}])
S("add_filter_sweep", track_id="Keys", kind="lowpass", resonance=1.6, curve="ease_in", sweeps=[
    {"start_beat": 176, "end_beat": 192, "from_hz": 450, "to_hz": 18000}])
S("add_filter_sweep", track_id="Pad", kind="lowpass", resonance=1.2, sweeps=[
    {"start_beat": 128, "end_beat": 160, "from_hz": 700, "to_hz": 5000},
    {"start_beat": 176, "end_beat": 192, "from_hz": 5000, "to_hz": 16000}])
S("add_filter_sweep", track_id="Riser", kind="highpass", resonance=2.5, curve="ease_in", sweeps=[
    {"start_beat": 176, "end_beat": 192, "from_hz": 150, "to_hz": 7000}])
S("write_automation", track_id="Riser", parameter="gain", points=[
    {"beat": 176, "value": -30}, {"beat": 191.9, "value": 0}, {"beat": 192.0, "value": -90}])
S("add_sidechain_pump", track_id="Bass", start_beat=64, end_beat=320, depth_db=5, release_beats=0.5, kick_track_id="Drums")
S("add_sidechain_pump", track_id="Keys", start_beat=32, end_beat=320, depth_db=7, release_beats=0.6, kick_track_id="Drums")
S("add_sidechain_pump", track_id="Organ", start_beat=192, end_beat=256, depth_db=8, release_beats=0.6, kick_track_id="Drums")

# ---- space
S("add_effect", track_id="Keys", effect_id="urn:dragonfly:room")
S("set_plugin_parameter", track_id="Keys", plugin="Dragonfly Room Reverb", parameter="Decay", value=1.8)
S("set_plugin_parameter", track_id="Keys", plugin="Dragonfly Room Reverb", parameter="Late Level", value=28)
S("set_plugin_parameter", track_id="Keys", plugin="Dragonfly Room Reverb", parameter="Low Cut", value=150)
S("add_effect", track_id="Organ", effect_id="urn:ardour:a-delay")
S("set_plugin_parameter", track_id="Organ", plugin="ACE Delay", parameter="Sync BPM", value=1)
S("set_plugin_parameter", track_id="Organ", plugin="ACE Delay", parameter="Divisor", value=3)
S("set_plugin_parameter", track_id="Organ", plugin="ACE Delay", parameter="Dotted", value=1)
S("set_plugin_parameter", track_id="Organ", plugin="ACE Delay", parameter="Dry/Wet", value=22)
S("set_plugin_parameter", track_id="Organ", plugin="ACE Delay", parameter="Feedback", value=35)
S("add_effect", track_id="Organ", effect_id="urn:dragonfly:room")
S("set_plugin_parameter", track_id="Organ", plugin="Dragonfly Room Reverb", parameter="Low Cut", value=200)
S("add_effect", track_id="Pad", effect_id="Dragonfly Hall Reverb")
S("add_effect", track_id="Riser", effect_id="Dragonfly Hall Reverb")

# ---- starting balance (refined from measured stems)
for t, db in {"Bass": 1.5, "Keys": -10, "Organ": -2, "Pad": -9}.items():   # from measured stems
    S("set_track_gain", track_id=t, gain_db=db)

S("set_plugin_parameter", track_id="Bass", plugin="Stereo Balance Control", parameter="Channel Assignment", value=4)  # mono bass

# ---- markers
for name, beat in (("Intro", 0), ("Groove", 64), ("Breakdown", 128), ("Build", 176), ("Drop", 192), ("Outro", 256)):
    S("add_marker", name=name, position_seconds=sec(beat))

print(len(CALLS), "tool calls")
