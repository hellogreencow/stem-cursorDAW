"""Afro house: a Keinemusic-style afro / deep house track made entirely with
Stem tool calls (2026-11-03). Inspired by the Rampa / &ME / Adam Port sound,
not copied: no melodies, lyrics or samples from anyone. The hand drums are
Hydrogen's GPL "circAfrique v4" djembes and duns (the Stem Afro House Kit),
the hook is an FM log drum (MDA DX10), the chant is Stem's own formant voice.

Run against a live Ardour 8.12 or 9.8 session with the Stem bridge loaded,
the Debian LV2s from LIVE_ARDOUR.md and `python -m stem.kits install`:

    python examples/afro_house_track.py

121 bpm, F minor (Fm9 | Fm9 | Dbmaj7 | Eb6), 104 bars, about 3:26:
Intro 16 (kick, shaker, rim clave; the congas and a filtered log drum join at
bar 9), Groove 16 (the full afro_house groove: congas call, bongos answer,
rolling sub pumped by the kick, log drum hook, low pad), Groove 2 16 (a low
chanted hook enters, dunun bells), Breakdown 16 (only the chant, the pad and
the shaker; the chant's delay throws), Build 8 (no snare roll, no silent
beat: the percussion comes back layer by layer under a noise swell and an
opening filter), Peak 24 (afro_house_tribal, the kick and sub back on the
one, a higher answer voice replies to the chant, the log drum answers an
octave up), Outro 8 (kick, shaker, rim). The tension is in the filter and the
percussion, not in an EDM drop.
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


BPM = 121
PROG = "Fm9 | Fm9 | Dbmaj7 | Eb6"
# sections, in beats
INTRO, GROOVE, GROOVE2, BREAK, BUILD, PEAK, OUTRO, END = 0, 64, 128, 192, 256, 288, 384, 416
PERC = ["conga_hi", "conga_lo", "conga_mute", "bongo_hi", "bongo_lo",
        "tom_hi", "tom_mid", "tom_lo", "tom_floor", "agogo_hi", "agogo_lo"]
TOPS = ["shaker", "hat", "rim", "clap"]

# ---- the playbook
g = S("get_style_guide", style="afro house")
why = missing_parts_message(g, ("drums", "bass", "mallet", "pad", "riser"))
if why:
    raise SystemExit(why)
I = g["instruments"]
S("set_tempo", bpm=BPM)

# ---- tracks: the kit split three ways so each part moves on its own
S("create_midi_track", name="Kick", instrument_id=I["drums"]["instrument_id"], preset=I["drums"]["preset"])
S("create_midi_track", name="Perc", instrument_id=I["drums"]["instrument_id"], preset=I["drums"]["preset"])
S("create_midi_track", name="Tops", instrument_id=I["drums"]["instrument_id"], preset=I["drums"]["preset"])
S("create_midi_track", name="Bass", instrument_id=I["bass"]["instrument_id"], preset=I["bass"]["preset"])
S("create_midi_track", name="Log Drum", instrument_id=I["mallet"]["instrument_id"], preset=I["mallet"]["preset"])
S("create_midi_track", name="Pad", instrument_id=I["pad"]["instrument_id"], preset=I["pad"]["preset"])
S("create_midi_track", name="Riser", instrument_id=I["riser"]["instrument_id"], preset=I["riser"]["preset"])

# ---- kick: tight, on the four, out for the breakdown and the build
S("insert_drum_pattern", track_id="Kick", style="afro_house", parts=["kick"], bars=48, start_beat=INTRO, seed=1)
S("insert_drum_pattern", track_id="Kick", style="afro_house", parts=["kick"], bars=32, start_beat=PEAK, seed=2)

# ---- tops: shaker, off-beat hat, rim clave, soft clap
S("insert_drum_pattern", track_id="Tops", style="afro_house_minimal", parts=["shaker", "rim"], bars=8, start_beat=INTRO, seed=3)
S("insert_drum_pattern", track_id="Tops", style="afro_house_minimal", bars=8, start_beat=32, seed=4)
S("insert_drum_pattern", track_id="Tops", style="afro_house", parts=TOPS, bars=32, start_beat=GROOVE, seed=5)
S("insert_drum_pattern", track_id="Tops", style="afro_house_break", parts=["shaker"], bars=16, start_beat=BREAK, seed=6, velocity_scale=0.85)
S("insert_drum_pattern", track_id="Tops", style="afro_house", parts=["shaker", "rim"], bars=4, start_beat=BUILD, seed=7)
S("insert_drum_pattern", track_id="Tops", style="afro_house", parts=["shaker", "rim", "hat"], bars=4, start_beat=BUILD + 16, seed=8)
S("insert_drum_pattern", track_id="Tops", style="afro_house_tribal", parts=TOPS, bars=24, start_beat=PEAK, seed=9)
S("insert_drum_pattern", track_id="Tops", style="afro_house_minimal", bars=8, start_beat=OUTRO, seed=10)

# ---- hand drums: congas call, bongos answer, toms turn the phrase, bells at the peak
S("insert_drum_pattern", track_id="Perc", style="afro_house", parts=PERC, bars=8, start_beat=32, seed=11, velocity_scale=0.8)
S("insert_drum_pattern", track_id="Perc", style="afro_house", parts=PERC, bars=16, start_beat=GROOVE, seed=12)
S("insert_drum_pattern", track_id="Perc", style="afro_house_tribal", parts=PERC, bars=16, start_beat=GROOVE2, seed=13)
S("insert_drum_pattern", track_id="Perc", style="afro_house_break", parts=PERC, bars=4, start_beat=BUILD, seed=14, velocity_scale=0.8)
S("insert_drum_pattern", track_id="Perc", style="afro_house", parts=PERC, bars=4, start_beat=BUILD + 16, seed=15, velocity_scale=0.9)
S("insert_drum_pattern", track_id="Perc", style="afro_house_tribal", parts=PERC, bars=24, start_beat=PEAK, seed=16)
S("humanize", track_id="Perc", timing_beats=0.01, velocity=6, seed=17)

# ---- the rolling sub: around the kick, never on it
S("insert_bassline", track_id="Bass", chords=PROG, style="afro_roll", octave=1, repeat_to_bars=32, start_beat=GROOVE)
S("insert_bassline", track_id="Bass", chords=PROG, style="afro_roll", octave=1, repeat_to_bars=24, start_beat=PEAK)

# ---- the log drum hook: two bars of F minor pentatonic, the second phrase of
# every four bars answers an octave up on its last three notes
MOTIF = [(0.0, 65, 104), (0.75, 68, 88), (1.5, 72, 96), (2.25, 70, 84), (2.75, 68, 90),
         (3.5, 65, 92), (4.5, 63, 86), (5.25, 65, 94), (6.0, 68, 88), (6.75, 65, 96)]


def hook(start, bars, vel=0):
    out = []
    for k in range(bars // 2):
        for i, (b, p, v) in enumerate(MOTIF):
            up = 12 if (k % 2 == 1 and i >= len(MOTIF) - 3) else 0
            out.append({"pitch": p + up, "start_beat": start + k * 8 + b,
                        "length_beats": 0.3, "velocity": max(1, v + vel)})
    return out


S("insert_midi_notes", track_id="Log Drum", notes=hook(32, 8, -16))       # the filtered tease
S("insert_midi_notes", track_id="Log Drum", notes=hook(GROOVE, 32))
S("insert_midi_notes", track_id="Log Drum", notes=hook(BUILD + 16, 4, -10))
S("insert_midi_notes", track_id="Log Drum", notes=hook(PEAK, 24))
S("humanize", track_id="Log Drum", timing_beats=0.006, velocity=5, seed=18)

# ---- the pad: the bed from the groove to the end of the peak
S("insert_chords", track_id="Pad", chords=PROG, rhythm="sustain", repeat_to_bars=80, start_beat=GROOVE, velocity=80, low=53, high=77)

# ---- the chant: a low group of voices, a call and then space
CALL = [(0.0, 1.0, 53), (1.0, 0.5, 56), (1.5, 1.0, 60), (2.75, 0.5, 58), (3.25, 0.75, 56)]
CALL2 = [(0.0, 1.0, 53), (1.0, 0.5, 56), (1.5, 0.75, 58), (2.5, 1.5, 60)]


def chant(start, bars, long=False):
    out = []
    for k in range(bars // 4):
        for ph, at in ((CALL, 0), (CALL2, 8)):
            for b, ln, p in ph:
                out.append({"beat": start + k * 16 + at + b,
                            "beats": ln * (1.6 if long else 1.0), "pitch": p})
    return out


S("render_vocal_chop", text="o-e ya ma o-e ya o", notes=chant(GROOVE2, 16), voice="male", layers=4,
  gate=0.9, scoop=1.0, fall=-1.5, name="Chant")
S("render_vocal_chop", text="o-e ya ma o-e ya o", notes=chant(BREAK, 16, long=True), voice="male", layers=4,
  gate=0.95, scoop=1.0, fall=-1.0, name="Chant Break")
S("render_vocal_chop", text="o-e ya ma o-e ya o", notes=chant(PEAK, 24), voice="male", layers=4,
  gate=0.9, scoop=1.0, fall=-1.5, name="Chant Peak")
# the answer: a higher voice fills the space after each call, at the peak
ANSWER = [(4.5, 0.5, 72), (5.0, 0.5, 70), (5.5, 1.5, 68)]
ans = [{"beat": PEAK + 32 + k * 8 + b, "beats": ln, "pitch": p}
       for k in range(8) for b, ln, p in ANSWER]
S("render_vocal_chop", text="e ye o", notes=ans, voice="female", layers=2, gate=0.85,
  scoop=2.0, name="Answer")

# ---- the build's swell: noise only, rising under the returning percussion
S("add_riser", track_id="Riser", start_beat=BUILD, end_beat=PEAK, from_db=-30, noise_db=-10)

# ---- shared space: one room reverb, one dotted-8th delay
S("create_bus", name="Reverb")
S("add_effect", track_id="Reverb", effect_id="urn:dragonfly:room")
for p_, v_ in {"Dry Level": 0, "Decay": 2.5, "Low Cut": 150}.items():
    S("set_plugin_parameter", track_id="Reverb", plugin="Dragonfly Room Reverb", parameter=p_, value=v_)
S("create_bus", name="Delay")
S("add_effect", track_id="Delay", effect_id="urn:ardour:a-delay")
for p_, v_ in {"Sync BPM": 1, "Divisor": 3, "Dotted": 1, "Dry/Wet": 100, "Feedback": 45, "LPF": 4000}.items():
    S("set_plugin_parameter", track_id="Delay", plugin="ACE Delay", parameter=p_, value=v_)
S("add_send", tracks=["Chant", "Chant Break", "Chant Peak"], bus_id="Reverb", level_db=-8)
S("add_send", tracks=["Answer"], bus_id="Reverb", level_db=-6)
S("add_send", tracks=["Log Drum"], bus_id="Reverb", level_db=-10)
S("add_send", tracks=["Pad"], bus_id="Reverb", level_db=-10)
S("add_send", tracks=["Perc"], bus_id="Reverb", level_db=-18)
S("add_send", tracks=["Chant", "Chant Peak", "Answer"], bus_id="Delay", level_db=-14)
S("add_send", tracks=["Log Drum"], bus_id="Delay", level_db=-14)
S("add_send", tracks=["Chant Break"], bus_id="Delay", level_db=-20)
# delay throws: the last word of each breakdown call rings out
throws = [{"beat": BREAK, "value": -20}]
for k in range(8):
    end = BREAK + k * 8 + 6.5
    throws += [{"beat": end - 0.05, "value": -20}, {"beat": end, "value": -2},
               {"beat": end + 1.5, "value": -2}, {"beat": end + 1.55, "value": -20}]
S("write_automation", track_id="Chant Break", parameter="send", bus_id="Delay", points=throws)

# ---- the music bus: log drum and pad, filtered as one
S("create_bus", name="Music", tracks=["Log Drum", "Pad"])
S("route_to_bus", tracks=["Reverb", "Delay"], bus_id="Music")
S("add_filter_sweep", track_id="Music", kind="lowpass", resonance=1.6, sweeps=[
    {"start_beat": 32, "end_beat": 64, "from_hz": 500, "to_hz": 18000, "curve": "ease_in"},
    {"start_beat": BREAK, "end_beat": BREAK + 32, "from_hz": 18000, "to_hz": 1500},
    {"start_beat": BREAK + 32, "end_beat": BUILD, "from_hz": 1500, "to_hz": 900},
    {"start_beat": BUILD, "end_beat": PEAK, "from_hz": 900, "to_hz": 18000, "curve": "ease_in"},
    {"start_beat": OUTRO, "end_beat": END, "from_hz": 18000, "to_hz": 800}])
# the pad's own slow sweep: it opens over the groove and swells in the breakdown
S("add_filter_sweep", track_id="Pad", kind="lowpass", resonance=1.2, sweeps=[
    {"start_beat": GROOVE, "end_beat": BREAK, "from_hz": 500, "to_hz": 2500},
    {"start_beat": BREAK, "end_beat": BUILD, "from_hz": 2500, "to_hz": 7000},
    {"start_beat": BUILD, "end_beat": PEAK, "from_hz": 7000, "to_hz": 2500},
    {"start_beat": PEAK, "end_beat": OUTRO, "from_hz": 2500, "to_hz": 4500}])
# (the pad's level lives in this curve: a fader under automation ignores set_track_gain)
S("write_automation", track_id="Pad", parameter="gain", points=[
    {"beat": GROOVE, "value": -16}, {"beat": BREAK - 4, "value": -16}, {"beat": BREAK + 16, "value": -10},
    {"beat": BUILD, "value": -10}, {"beat": PEAK, "value": -14}])

# ---- the pump: sub and music bus breathe with the kick
for a, b in ((GROOVE, BREAK), (PEAK, OUTRO)):
    S("add_sidechain_pump", track_id="Bass", kick_track_id="Kick", start_beat=a, end_beat=b, depth_db=5, release_beats=0.5)
    S("add_sidechain_pump", track_id="Music", kick_track_id="Kick", start_beat=a, end_beat=b, depth_db=3, release_beats=0.6)
S("set_plugin_parameter", track_id="Bass", plugin="Stereo Balance Control", parameter="Channel Assignment", value=4)

# ---- the hand drums drift: a slow auto-pan at the peak
pan = [{"beat": PEAK + k * 16, "value": (-0.3 if k % 2 == 0 else 0.3)} for k in range(7)]
S("write_automation", track_id="Perc", parameter="pan", points=pan)
S("add_compressor", track_id="Perc", character="punch")

# ---- balance, from solo exports of the peak on stock Ardour 9.8 (2026-11-03, LUFS of
# each part alone through the master): kick the reference, the hand drums ~3 LU under,
# the sub ~2 under (it reads low on a K-weighted meter), tops and chant ~5 under,
# the log drum ~6 under, the pad ~9 under (its level is in its gain curve above)
for t, db in {"Kick": 2, "Perc": -8, "Tops": -8.5, "Bass": 1, "Log Drum": 1,
              "Chant": -7.5, "Chant Break": -5, "Chant Peak": -7.5, "Answer": -13}.items():
    S("set_track_gain", track_id=t, gain_db=db)

S("add_master_chain", drive_db=3.0)
S("write_automation", track_id="Master", parameter="gain", points=[
    {"beat": END - 16, "value": 0}, {"beat": END, "value": -14}, {"beat": END + 4, "value": -90}])
for name, beat in (("Intro", INTRO), ("Groove", GROOVE), ("Groove 2", GROOVE2), ("Breakdown", BREAK),
                   ("Build", BUILD), ("Peak", PEAK), ("Outro", OUTRO)):
    S("add_marker", name=name, beat=beat)
print(len(CALLS), "tool calls,", len(ERRORS), "errors", flush=True)
if ERRORS:
    print("failed:", ", ".join(sorted({t for t, _ in ERRORS})), flush=True)
    if __name__ == "__main__":
        raise SystemExit(1)  # a replay with errors is not a clean render
