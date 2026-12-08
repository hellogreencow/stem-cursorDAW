"""The deep house proof track, v4 (2026-10-29; v3 2026-10-22, v2 2026-10-20): the same intro and groove,
then a heavy, French house build and drop, as the Stem tool calls that made it.

Run against a live Ardour 8.12 or 9.8 session with the Stem bridge loaded and the
Debian LV2s from LIVE_ARDOUR.md ("Heavy drop") installed, plus
`python -m stem.kits install`:

    python examples/deep_house_track.py

122 bpm, A minor, 80 bars: Intro 16, Groove 16, Breakdown 8, Build 8,
Drop 16 (a robot lead joins for the second 8; v3: a real vocoder saying
words Stem rendered itself, when Calf Vocoder is installed), Outro 16. Every musical and
mixing decision goes through a tool, including the music bus, the pump, the
drive, the riser and the master chain; the only things outside Stem are
Ardour's export and the MP3 encode. Measured on v4 after MP3 (LIVE_ARDOUR.md):
groove -14.4 LUFS, breakdown -18.8, drop -12.0, true peak -1.5 dBTP; 1.0-1.6 dB
more at 3-10 kHz than v3 with 2-5 kHz no higher. v4 shares one reverb bus
through sends and uses add_master_chain's defaults (air shelf, -2.5 ceiling).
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
        print("!!", tool, json.dumps(kw)[:200], "->", r["error"][:300])
    return r


BPM = 122
def sec(beat): return beat * 60.0 / BPM
PROG = "Am9 | Dm9 | Fmaj7 Em7 | Dm9"

# ---- playbooks
g = S("get_style_guide", style="deep house")
fh = S("get_style_guide", style="french house")
print("fh instruments:", json.dumps(fh.get("instruments"))[:1500], "missing:", fh.get("missing"), flush=True)
S("list_effects", query="saturat")
S("set_tempo", bpm=BPM)
I, F = g["instruments"], fh["instruments"]
for guide, parts in ((g, ("drums", "bass", "keys", "pad")),
                     (fh, ("drums", "bass", "stabs", "noise", "pitch_riser"))):
    why = missing_parts_message(guide, parts)
    if why:
        raise SystemExit(why)

# ---- tracks: the deep house parts Oli liked, plus the drop's
S("create_midi_track", name="Drums", instrument_id=I["drums"]["instrument_id"], preset=I["drums"]["preset"])
S("create_midi_track", name="Heavy", instrument_id=F["drums"]["instrument_id"], preset=F["drums"]["preset"])
S("create_midi_track", name="Bass", instrument_id=I["bass"]["instrument_id"], preset=I["bass"]["preset"])
S("create_midi_track", name="Riff", instrument_id=F["bass"]["instrument_id"], preset=F["bass"]["preset"])
S("create_midi_track", name="Keys", instrument_id=I["keys"]["instrument_id"], preset=I["keys"]["preset"])
S("create_midi_track", name="Stabs", instrument_id=F["stabs"]["instrument_id"], preset=F["stabs"]["preset"])
# the robot lead: a real vocoder when Calf Vocoder is installed (v3), else
# the formant saw of v2
VOCODER = bool(fh.get("effects_installed", {}).get("Calf Vocoder")) and "vocoder_carrier" in F
if VOCODER:
    S("create_midi_track", name="Lead", instrument_id=F["vocoder_carrier"]["instrument_id"],
      preset=F["vocoder_carrier"]["preset"])
    for p, v in fh["sound_setup"]["vocoder_carrier"].items():
        S("set_plugin_parameter", track_id="Lead", plugin=0, parameter=p, value=v)
else:
    S("create_midi_track", name="Lead", instrument_id=F["lead"]["instrument_id"], preset=F["lead"]["preset"])
S("create_midi_track", name="Pad", instrument_id=I["pad"]["instrument_id"], preset=I["pad"]["preset"])
S("create_midi_track", name="Riser", instrument_id=F["noise"]["instrument_id"], preset=F["noise"]["preset"])
S("create_midi_track", name="Glide", instrument_id=F["pitch_riser"]["instrument_id"], preset=F["pitch_riser"]["preset"])

# the keys: the playbook's brighter ePiano settings (open above 2 kHz)
for p, v in I["keys"].get("set_parameters", {}).items():
    S("set_plugin_parameter", track_id="Keys", plugin=0, parameter=p, value=v)
# the riff bass: Calf Monosynth set up from the playbook's sound_setup
for p, v in fh["sound_setup"]["bass"].items():
    S("set_plugin_parameter", track_id="Riff", plugin=0, parameter=p, value=v)
for p, v in {"Osc1 Wave": 0, "Osc2 Wave": 0, "O1<>2 Detune": 22, "Filter": 1, "Cutoff": 600,
             "Resonance": 2.5, "Env->Cutoff": 0, "Volume": 0.5}.items():
    S("set_plugin_parameter", track_id="Glide", plugin=0, parameter=p, value=v)

# ---- drums: deep house kit for intro / groove / breakdown / outro
S("insert_drum_pattern", track_id="Drums", style="deep_house_minimal", bars=8, start_beat=0, seed=1)
S("insert_drum_pattern", track_id="Drums", style="deep_house", bars=8, start_beat=32, seed=2)
S("insert_drum_pattern", track_id="Drums", style="deep_house", bars=16, start_beat=64, seed=3)
S("humanize", track_id="Drums", start_beat=64, end_beat=128, timing_beats=0.012, velocity=4, seed=7, lock_pitches=[35, 36])
S("insert_drum_pattern", track_id="Drums", style="french_house_break", bars=8, start_beat=128, seed=4)
S("insert_drum_pattern", track_id="Drums", style="deep_house", bars=8, start_beat=256, seed=8)
S("insert_drum_pattern", track_id="Drums", style="deep_house_minimal", bars=8, start_beat=288, seed=9)
S("insert_midi_notes", track_id="Drums", notes=[{"pitch": 49, "start_beat": 256, "length_beats": 2, "velocity": 84, "channel": 9}])
# heavy kit: the roll, then the drop
S("insert_drum_pattern", track_id="Heavy", style="snare_roll", bars=8, start_beat=160, velocity_scale=0.6)
S("insert_drum_pattern", track_id="Heavy", style="french_house", bars=16, start_beat=192, seed=12)
S("insert_midi_notes", track_id="Heavy", notes=[
    {"pitch": 55, "start_beat": 188, "length_beats": 4, "velocity": 110, "channel": 9},   # reverse crash into the one
    {"pitch": 57, "start_beat": 192, "length_beats": 2, "velocity": 120, "channel": 9},   # impact
    {"pitch": 49, "start_beat": 192, "length_beats": 2, "velocity": 112, "channel": 9},   # electronic crash
    {"pitch": 55, "start_beat": 220, "length_beats": 4, "velocity": 90, "channel": 9},
    {"pitch": 49, "start_beat": 224, "length_beats": 2, "velocity": 104, "channel": 9}])
# weight: a second, sub-heavy kick under the punchy one on every beat of the drop
S("insert_midi_notes", track_id="Heavy", notes=[{"pitch": 35, "start_beat": 192 + i, "length_beats": 0.25, "velocity": 104, "channel": 9} for i in range(64)])

# ---- keys (kept from v1), pad
S("insert_chords", track_id="Keys", chords="Am9 | Dm9", rhythm="stabs", push=True, repeat_to_bars=24, start_beat=32, velocity=84)
S("insert_chords", track_id="Keys", chords="Fmaj7 | Em7 | Dm9 | Am9", rhythm="deep", repeat_to_bars=8, start_beat=128, velocity=78)
S("insert_chords", track_id="Keys", chords="Dm9 | Dm9 | E7#9 | E7#9", rhythm="pulse8", repeat_to_bars=8, start_beat=160, velocity=62, gate=0.6)
S("insert_chords", track_id="Keys", chords=PROG, rhythm="stabs", push=True, repeat_to_bars=16, start_beat=192, velocity=80)
S("insert_chords", track_id="Keys", chords="Am9 | Dm9", rhythm="deep", repeat_to_bars=16, start_beat=256, velocity=76)
S("humanize", track_id="Keys", timing_beats=0.008, velocity=6, seed=11)
S("insert_chords", track_id="Pad", chords="Fmaj7 | Em7 | Dm9 | Am9 | Dm9 | Dm9 | E7#9 | E7#9 | Dm9 | Dm9 | E7#9 | E7#9", rhythm="sustain", start_beat=128, velocity=86, low=52, high=76)

# ---- basses: the rolling line for the groove and outro; the riff for build and drop
S("insert_bassline", track_id="Bass", chords="Am9 | Dm9", style="deep_house", octave=1, repeat_to_bars=16, start_beat=64)
S("insert_bassline", track_id="Bass", chords="Am9 | Dm9", style="deep_house", octave=1, repeat_to_bars=8, start_beat=256)
S("insert_bassline", track_id="Riff", chords="Dm9 | Dm9 | E7#9 | E7#9", style="french_riff", octave=2, repeat_to_bars=8, start_beat=160)
S("insert_bassline", track_id="Riff", chords=PROG, style="french_riff", octave=2, repeat_to_bars=16, start_beat=192)

# ---- saw chops and the robot lead
S("insert_chords", track_id="Stabs", chords=PROG, rhythm="chop", repeat_to_bars=8, start_beat=192, velocity=104, low=57, high=81, gate=0.85)
S("insert_chords", track_id="Stabs", chords=PROG, rhythm="anthem", repeat_to_bars=8, start_beat=224, velocity=106, low=57, high=81, gate=0.9)
motif = [(69, 0.0, 0.5), (72, 0.75, 0.25), (76, 1.5, 0.5), (74, 2.5, 0.25), (72, 3.0, 0.5), (69, 3.5, 0.4),
         (76, 4.0, 0.75), (74, 5.0, 0.25), (72, 5.5, 0.5), (71, 6.25, 0.25), (69, 6.5, 1.25)]
lead = []
for k in range(4):
    for p, st, ln in motif:
        if k == 3 and st >= 6.0:
            p = 79 if st == 6.25 else 81           # the last phrase answers up high
        lead.append({"pitch": p, "start_beat": 224 + k * 8 + st, "length_beats": ln, "velocity": 100 + (6 if st == 0 else 0)})
if VOCODER:
    # an octave down: the carrier's harmonics then sit close enough to
    # carry the vowels (measured, LIVE_ARDOUR.md "Vocoder")
    for n in lead:
        n["pitch"] -= 12
S("insert_midi_notes", track_id="Lead", notes=lead)
if VOCODER:
    # one syllable per note: 11 notes a phrase, four phrases
    words = "we can feel the mu-sic tak-ing o-ver now " * 4
    voice = S("render_robot_voice", text=words, follow_track="Lead", start_beat=224, name="Robot Voice")
    if voice.get("track_id"):  # a failed render is already counted; keep going
        S("add_vocoder", track_id="Lead", modulator_id=voice["track_id"], character="robot")

# ---- the riser: designed sweep, cut on the one
S("add_riser", track_id="Riser", start_beat=160, end_beat=192, pitch_track_id="Glide", from_pitch=45, rise_semitones=24, from_db=-26, noise_db=3, pitch_db=-15)

# ---- sound design on the parts
S("add_drive", track_id="Riff", amount="heavy", distort=True)
S("add_effect", track_id="Riff", effect_id="Stereo Balance Control")
S("set_plugin_parameter", track_id="Riff", plugin="Stereo Balance Control", parameter="Channel Assignment", value=4)
S("write_automation", track_id="Riff", parameter="plugin", plugin=0, plugin_parameter="Cutoff", points=[
    {"beat": 192, "value": 380}, {"beat": 208, "value": 1100}, {"beat": 223.9, "value": 420},
    {"beat": 240, "value": 1600}, {"beat": 255.9, "value": 520}])
S("add_effect", track_id="Stabs", effect_id="Calf Phaser")
S("set_plugin_parameter", track_id="Stabs", plugin="Calf Phaser", parameter="Mod rate", value=0.18)
S("set_plugin_parameter", track_id="Stabs", plugin="Calf Phaser", parameter="Amount", value=0.8)
S("add_filter_sweep", track_id="Stabs", kind="lowpass", resonance=1.8, sweeps=[
    {"start_beat": 192, "end_beat": 208, "from_hz": 2200, "to_hz": 16000},
    {"start_beat": 208, "end_beat": 224, "from_hz": 16000, "to_hz": 3500},
    {"start_beat": 224, "end_beat": 240, "from_hz": 3500, "to_hz": 18000},
    {"start_beat": 240, "end_beat": 256, "from_hz": 18000, "to_hz": 5000}])
S("add_effect", track_id="Lead", effect_id="Stereo Balance Control")
S("set_plugin_parameter", track_id="Lead", plugin="Stereo Balance Control", parameter="Channel Assignment", value=4)
S("add_effect", track_id="Lead", effect_id="urn:ardour:a-delay")
S("set_plugin_parameter", track_id="Lead", plugin="ACE Delay", parameter="Sync BPM", value=1)
S("set_plugin_parameter", track_id="Lead", plugin="ACE Delay", parameter="Divisor", value=3)
S("set_plugin_parameter", track_id="Lead", plugin="ACE Delay", parameter="Dotted", value=1)
S("set_plugin_parameter", track_id="Lead", plugin="ACE Delay", parameter="Dry/Wet", value=20)
S("add_effect", track_id="Riser", effect_id="Dragonfly Hall Reverb")
S("add_compressor", track_id="Heavy", character="punch")
S("add_drive", track_id="Heavy", amount="warm")

# ---- the music bus: everything melodic, filtered, driven, glued, pumped
S("create_bus", name="Music", tracks=["Bass", "Riff", "Keys", "Stabs", "Lead", "Pad"])
# v4: one shared room (the deep house playbook's "one shared reverb") instead of a
# reverb on the keys and another on the pad. Its return feeds the music bus, so the
# build's closing filter, the vacuum and the pump act on the tails too, as they did
# when the reverbs sat on the tracks. The riser keeps its own hall: it lives outside
# the music bus and its sweep is the build.
S("create_bus", name="Reverb")
S("add_effect", track_id="Reverb", effect_id="urn:dragonfly:room")
for p_, v_ in {"Dry Level": 0, "Decay": 1.8, "Low Cut": 150}.items():
    S("set_plugin_parameter", track_id="Reverb", plugin="Dragonfly Room Reverb", parameter=p_, value=v_)
S("route_to_bus", tracks=["Reverb"], bus_id="Music")
S("add_send", tracks=["Keys"], bus_id="Reverb", level_db=-12)
S("add_send", tracks=["Pad"], bus_id="Reverb", level_db=-10)
S("add_filter_sweep", track_id="Music", kind="lowpass", resonance=3.5, sweeps=[
    {"start_beat": 128, "end_beat": 160, "from_hz": 18000, "to_hz": 1400},
    {"start_beat": 160, "end_beat": 191.9, "from_hz": 1400, "to_hz": 240},
    {"start_beat": 191.95, "end_beat": 192.0, "from_hz": 240, "to_hz": 18000},
    {"start_beat": 288, "end_beat": 320, "from_hz": 18000, "to_hz": 700}])
S("add_drive", track_id="Music", amount="gritty")
S("add_compressor", track_id="Music", character="glue")
S("add_sidechain_pump", track_id="Music", kick_track_id="Drums", start_beat=32, end_beat=128, depth_db=6, release_beats=0.6)
S("add_sidechain_pump", track_id="Music", kick_track_id="Heavy", start_beat=192, end_beat=256, depth_db=10, release_beats=0.55)
S("add_sidechain_pump", track_id="Music", kick_track_id="Drums", start_beat=256, end_beat=320, depth_db=6, release_beats=0.6)
# the vacuum: the last beat before the drop
S("write_automation", track_id="Music", parameter="gain", points=[
    {"beat": 126, "value": 0}, {"beat": 128, "value": -4.5}, {"beat": 160, "value": -4.5},
    {"beat": 190.98, "value": 0}, {"beat": 191.0, "value": -30}, {"beat": 191.97, "value": -30}, {"beat": 192.0, "value": 0}])

# ---- balance (first pass; refined from measured stems)
for t, db in {"Bass": 1.5, "Keys": -10, "Pad": -12, "Stabs": -12, "Lead": -7, "Heavy": -1.5}.items():
    S("set_track_gain", track_id=t, gain_db=db)

# the riff: held back under the build's closing filter, full in the drop
S("write_automation", track_id="Riff", parameter="gain", points=[
    {"beat": 160, "value": -6}, {"beat": 191.9, "value": -1}, {"beat": 192, "value": 5}, {"beat": 256, "value": 5}])
# v4: with the master's air shelf the sections around the drop measured 1-1.6 LU
# louder than v3 and the drop 0.4 LU quieter (drop over groove 1.0 LU, v3 2.5),
# so the limiter is driven less outside the drop and a little more in it
S("add_master_chain", drive_db=2.5)
# the drop slams: the limiter is driven 5.8 dB harder for its 16 bars
S("write_automation", track_id="Master", parameter="plugin", plugin="x42-dpl - Digital Peak Limiter Stereo", plugin_parameter="Input Gain", points=[
    {"beat": 0, "value": 2.5}, {"beat": 191.95, "value": 2.5}, {"beat": 192, "value": 8.3}, {"beat": 255.95, "value": 8.3}, {"beat": 256, "value": 2.5}])

# a short fade at the very end
S("write_automation", track_id="Master", parameter="gain", points=[
    {"beat": 312, "value": 0}, {"beat": 320, "value": -12}, {"beat": 323.5, "value": -90}])
for name, beat in (("Intro", 0), ("Groove", 64), ("Breakdown", 128), ("Build", 160), ("Drop", 192), ("Outro", 256)):
    S("add_marker", name=name, beat=beat)
print(len(CALLS), "tool calls,", len(ERRORS), "errors", flush=True)
if ERRORS:
    print("failed:", ", ".join(sorted({t for t, _ in ERRORS})), flush=True)
    if __name__ == "__main__":
        raise SystemExit(1)  # a replay with errors is not a clean render
