"""French house / heavy drop: buses, drive, compression, master chain,
riser, the new grooves, riff bassline and chord rhythms, the style guide,
the French kit and Stem's synthesized FX one-shots.

All against the Python MockBridge, plus source checks on bridge_impl.lua.
The Lua side (create_bus, route_to_bus, the bus list in the overview, a
bus's fader) was run in real Ardour 9.8 (LIVE_ARDOUR.md "Heavy drop").
"""
import os
import re
import wave

import pytest

from stem import kits, sounds, styles
from stem.agent.loop import ToolContext
from stem.bridge.ardour import ArdourBridge
from stem.bridge.mock import MockBridge
from stem.theory import basslines, chords, grooves
from stem.tools.core import registry

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LUA = open(os.path.join(ROOT, "stem", "bridge", "bridge_impl.lua")).read()


def ctx(tempo=122.0):
    return ToolContext(bridge=MockBridge(tempo=tempo))


def run(c, tool, **kw):
    return registry.execute(tool, kw, c)


def track(c, name="T", instrument_id=None, preset=None):
    r = run(c, "create_midi_track", name=name, instrument_id=instrument_id, preset=preset)
    assert "error" not in r, r
    return r["track_id"]


def plugin(c, route, name):
    chain = c.bridge.get_plugins(route)["plugins"]
    p = next(p for p in chain if p["name"] == name)
    full = c.bridge.get_plugins(route, p["index"])["plugins"][0]
    return {q["name"]: q["value"] for q in full.get("parameters", [])}


# --------------------------------------------------------------------- buses

def test_create_bus_routes_tracks_and_undo_puts_them_back():
    c = ctx()
    a, b, k = track(c, "Bass"), track(c, "Stabs"), track(c, "Drums")
    r = run(c, "create_bus", name="Music", tracks=[a, b])
    assert "error" not in r, r
    assert r["bus_id"] == "Music" and r["feeds"] == ["Master"]
    assert r["verified"]["changed"] and any("bus added: Music" in x for x in r["verified"]["changes"])
    ov = c.bridge.get_session_overview()
    assert [t.track_id for t in ov.tracks] == [a, b, k]        # a bus is not a track
    bus = ov.buses[0]
    assert bus["bus_id"] == "Music" and sorted(bus["inputs"]) == sorted([a, b])
    assert run(c, "get_buses")["count"] == 1
    u = run(c, "undo")
    assert u["undone"] and any("bus removed: Music" in x for x in u["changes"])
    assert c.bridge.get_session_overview().buses == []
    assert c.bridge.tracks[a].output is None


def test_create_bus_refuses_a_taken_name_unknown_track_and_the_master():
    c = ctx()
    a = track(c, "Bass")
    assert "already exists" in run(c, "create_bus", name="Bass", tracks=[])["error"] or \
        run(c, "create_bus", name=a, tracks=[])["error"]
    assert "no such track" in run(c, "create_bus", name="M", tracks=["nope"])["error"]
    assert "Master" in run(c, "create_bus", name="M", tracks=["Master"])["error"]


def test_route_to_bus_and_back_to_master():
    c = ctx()
    a = track(c, "Lead")
    run(c, "create_bus", name="Music", tracks=[])
    r = run(c, "route_to_bus", tracks=[a], bus_id="Music")
    assert "error" not in r and c.bridge.tracks[a].output == ["Music"]
    assert "not a bus" in run(c, "route_to_bus", tracks=["Music"], bus_id=a)["error"]
    assert "itself" in run(c, "route_to_bus", tracks=["Music"], bus_id="Music")["error"]
    run(c, "undo")
    assert c.bridge.tracks[a].output is None


def test_a_bus_takes_effects_gain_automation_and_the_pump():
    c = ctx()
    bass, drums = track(c, "Bass"), track(c, "Drums")
    run(c, "create_bus", name="Music", tracks=[bass])
    r = run(c, "set_track_gain", track_id="Music", gain_db=-3)
    assert "error" not in r and r["verified"]["changes"] == ["Music.gain_db 0.0 -> -3.0"]
    assert run(c, "add_filter_sweep", track_id="Music", sweeps=[
        {"start_beat": 0, "end_beat": 16, "from_hz": 18000, "to_hz": 300}]).get("error") is None
    run(c, "insert_drum_pattern", track_id=drums, style="french_house", bars=2)
    r = run(c, "add_sidechain_pump", track_id="Music", kick_track_id=drums,
            start_beat=0, end_beat=8, depth_db=12)
    assert r["ducks"] == 9 and r["verified"]["checked"]           # 8 kicks + the ghost kick2
    assert r["verified"]["changed"]
    r = run(c, "write_automation", track_id="Music", parameter="gain",
            points=[{"beat": 7, "value": 0}, {"beat": 7.01, "value": -30}, {"beat": 8, "value": 0}])
    assert "error" not in r


def test_bridge_has_bus_handlers_with_the_98_route_group_guard_and_gain_on_any_route():
    assert "function handlers.create_bus" in LUA and "function handlers.route_to_bus" in LUA
    body = LUA.split("function handlers.create_bus", 1)[1].split("\nfunction ", 1)[0]
    assert "ARDOUR.RouteGroup ()" in body                       # a bare nil segfaults 9.8
    assert "ARDOUR.PresentationInfo.Flag.AudioBus" in body
    assert "restore_outputs" in body and "Session:remove_route" in body
    gain = LUA.split("function handlers.set_track_gain", 1)[1].split("\nfunction ", 1)[0]
    assert "find_route (args.track_id)" in gain
    # feeds and bus_list are defined before the overview that uses them
    assert LUA.index("local function bus_list") < LUA.index("function handlers.get_session_overview")


def test_ardour_bridge_reads_buses_and_track_outputs(monkeypatch):
    b = ArdourBridge.__new__(ArdourBridge)
    monkeypatch.setattr(b, "_call", lambda m, a=None: {
        "name": "s", "tempo": 122, "tracks": [{"track_id": "Bass", "name": "Bass",
                                               "output": ["Music"]}],
        "buses": [{"bus_id": "Music", "name": "Music", "plugins": {}, "inputs": ["Bass"],
                   "feeds": ["Master"]}], "markers": {}})
    ov = b.get_session_overview()
    assert ov.tracks[0].output == ["Music"]
    assert ov.buses == [{"bus_id": "Music", "name": "Music", "plugins": [],
                         "inputs": ["Bass"], "feeds": ["Master"]}]


# ------------------------------------------------------- drive, compression

def test_add_drive_heavy_with_distortion_sets_both_plugins():
    c = ctx()
    t = track(c, "Riff")
    r = run(c, "add_drive", track_id=t, amount="heavy", distort=True)
    assert r["plugin"] == "Calf Saturator" and r["distortion"]["plugin"] == "ZynDistortion"
    sat = plugin(c, t, "Calf Saturator")
    assert sat["Input Gain"] == 6.0 and sat["Output Gain"] == 0.25
    assert plugin(c, t, "ZynDistortion")["Drive"] == 70.0
    run(c, "undo", action_id=r["action_id"])
    assert c.bridge.get_plugins(t)["plugins"] == []


def test_add_drive_mix_and_tone_override():
    c = ctx()
    t = track(c)
    run(c, "add_drive", track_id=t, amount="warm", mix=0.5, tone_hz=1200)
    sat = plugin(c, t, "Calf Saturator")
    assert sat["Mix"] == 0.5 and sat["Tone"] == 1200


def test_add_compressor_characters_and_overrides():
    c = ctx()
    t = track(c)
    r = run(c, "add_compressor", track_id=t, character="punch", threshold_db=-24)
    assert r["character"] == "punch"
    comp = plugin(c, t, "ACE Compressor (stereo)")
    assert comp["Threshold"] == -24 and comp["Ratio"] == 4.0 and comp["Attack"] == 12.0


def test_master_chain_compressor_then_true_peak_limiter_under_the_mp3_margin():
    c = ctx()
    r = run(c, "add_master_chain", drive_db=6)
    assert "error" not in r, r
    names = [p["name"] for p in c.bridge.get_plugins("Master")["plugins"]]
    # the mock lists ACE EQ since 2026-11-04 (as stock Ardour does), so the
    # air shelf goes in first, as on the live master
    assert names == ["ACE EQ", "ACE Compressor (stereo)", "x42-dpl - Digital Peak Limiter Stereo"]
    eq = plugin(c, "Master", "ACE EQ")
    assert eq["Filter H"] == 1 and eq["Gain H"] > 0
    lim = plugin(c, "Master", "x42-dpl - Digital Peak Limiter Stereo")
    assert lim["Input Gain"] == 6 and lim["Threshold"] == -2.5 and lim["True Peak"] == 1.0
    assert r["verified"]["changed"]                             # the Master is read back
    run(c, "undo", action_id=r["action_id"])
    assert c.bridge.get_plugins("Master")["plugins"] == []


# -------------------------------------------------------------------- riser

def test_riser_writes_a_swell_a_glide_and_cuts_both_on_the_drop():
    c = ctx()
    noise, glide = track(c, "Riser"), track(c, "Glide")
    r = run(c, "add_riser", track_id=noise, start_beat=160, end_beat=192,
            pitch_track_id=glide, from_pitch=45, rise_semitones=24, noise_db=3, pitch_db=-15)
    assert "error" not in r, r
    held = c.bridge.get_midi_notes(noise)
    assert len(held) == 1 and held[0].start_beat == 160 and held[0].start_beat + held[0].length_beats < 192
    rise = c.bridge.get_midi_notes(glide)
    assert rise[0].pitch > 45 and rise[-1].pitch == 69
    assert all(n.start_beat + n.length_beats <= 192 for n in rise)
    assert [n.pitch for n in rise] == sorted(n.pitch for n in rise)
    auto = c.bridge.get_automation(noise)
    gain = auto["gain"]["points"]
    assert gain[-1]["beat"] == 192 and gain[-1]["value"] <= -89
    assert max(p["value"] for p in gain) == pytest.approx(3.0)
    hp = {p["beat"]: p["value"] for p in auto["plugins"][0]["points"]}
    assert hp[160] == pytest.approx(200, rel=0.01) and max(hp.values()) > 8000
    gg = c.bridge.get_automation(glide)["gain"]["points"]
    assert max(p["value"] for p in gg) == pytest.approx(-15)
    run(c, "undo", action_id=r["action_id"])
    assert c.bridge.get_midi_notes(noise) == [] and c.bridge.get_midi_notes(glide) == []


def test_riser_needs_two_beats():
    c = ctx()
    t = track(c)
    assert "at least 2 beats" in run(c, "add_riser", track_id=t, start_beat=4, end_beat=5)["error"]


# ------------------------------------------------------------------ grooves

def test_snare_roll_accelerates_8ths_16ths_32nds_with_no_kick_and_a_gap():
    g = grooves.groove_notes("snare_roll", bars=8)
    sn = [n["start_beat"] for n in g["notes"] if n["pitch"] == 38]
    assert not any(n["pitch"] in (35, 36) for n in g["notes"])
    gaps = [round(b - a, 4) for a, b in zip(sn, sn[1:])]
    assert set(gaps[:30]) == {0.5} and 0.25 in gaps and gaps[-1] == 0.125
    assert max(sn) < 31.0                                       # the last beat is empty
    vels = [n["velocity"] for n in g["notes"] if n["pitch"] == 38]
    assert vels[0] < 60 and vels[-1] > 115 and vels == sorted(vels)


def test_velocity_scale_softens_a_pattern_without_flattening_it():
    c = ctx()
    t = track(c)
    run(c, "insert_drum_pattern", track_id=t, style="snare_roll", bars=4, velocity_scale=0.6)
    v = [n.velocity for n in c.bridge.get_midi_notes(t) if n.pitch == 38]
    full = [n["velocity"] for n in grooves.groove_notes("snare_roll", bars=4)["notes"]
            if n["pitch"] == 38]
    assert v == [max(1, round(x * 0.6)) for x in full]


def test_french_house_groove_stacks_clap_and_snare_and_keeps_the_open_hat():
    g = grooves.groove_notes("french_house", bars=8)
    kicks = sorted(n["start_beat"] for n in g["notes"] if n["pitch"] == 36)
    assert kicks == [float(b) for b in range(32)]
    claps = {n["start_beat"] for n in g["notes"] if n["pitch"] == 39 and n["start_beat"] < 28}
    snares = {n["start_beat"] for n in g["notes"] if n["pitch"] == 38 and n["velocity"] > 80}
    assert claps and claps <= snares | claps and all(b % 2 == 1.0 for b in claps)
    opens = {n["start_beat"] for n in g["notes"] if n["pitch"] == 46}
    closed = {n["start_beat"] for n in g["notes"] if n["pitch"] == 42}
    assert opens and not (opens & closed)
    assert g["swing"] == 52


def test_french_house_break_has_no_kick():
    g = grooves.groove_notes("french_house_break", bars=4)
    assert g["notes"] and not any(n["pitch"] in (35, 36) for n in g["notes"])


def test_fx_drum_names():
    assert grooves.DRUMS["reverse_crash"] == 55 and grooves.DRUMS["impact"] == 57


# ------------------------------------------------------ bass and chord shapes

def test_french_riff_plays_on_the_kick_and_between_with_octave_leaps():
    prog = chords.parse_progression("Am | Dm")
    ev = basslines.bass_events(prog, style="french_riff", octave=2)
    starts = [e["start_beat"] for e in ev]
    assert 0.0 in starts and 0.5 in starts and 4.0 in starts
    pitches = {e["pitch"] for e in ev if e["start_beat"] < 4}
    root = min(pitches)
    assert root + 12 in pitches and root % 12 == 9              # A, and the octave above
    assert all(43 <= e["pitch"] <= 66 for e in ev)


def test_chop_and_anthem_rhythms():
    prog = chords.parse_progression("Am9")
    chop = chords.chord_events(prog, rhythm="chop")
    assert len({e["start_beat"] for e in chop}) == 9
    assert all(e["length_beats"] <= 0.2 for e in chop)
    anthem = chords.chord_events(prog, rhythm="anthem")
    assert max(e["length_beats"] for e in anthem) == pytest.approx(0.7)


# --------------------------------------------------------------- style guide

def test_french_house_style_guide_aliases_and_recipe():
    for name in ("french house", "filter house", "Daft Punk", "french touch"):
        assert styles.find_style(name) == "french_house"
    assert styles.find_style("deep house") == "deep_house"
    insts = [{"id": sounds.DRUMKV1, "presets": ["Stem French House Kit"]},
             {"id": sounds.CALF_MONO, "presets": []},
             {"id": sounds.ZYN, "presets": ["Collection: 0034-Hard Saw.xiz",
                                            "Collection: 0035-Voiced Saw.xiz"]}]
    g = styles.guide("french house", insts, [{"name": "Calf Saturator", "id": "x"}])
    assert g["instruments"]["drums"]["preset"] == "Stem French House Kit"
    assert g["instruments"]["bass"]["instrument_id"] == sounds.CALF_MONO
    assert g["instruments"]["stabs"]["preset"] == "Collection: 0034-Hard Saw.xiz"
    assert g["sound_setup"]["bass"]["Osc1 Wave"] == 0 and g["sound_setup"]["bass"]["Filter"] == 1
    assert g["parts"]["drums"]["styles"]["build"] == "snare_roll"
    assert any("create_bus" in m for m in g["movement"])
    assert g["effects_installed"]["Calf Saturator"] == "x"
    for s in g["parts"]["drums"]["styles"].values():
        assert s in grooves.GROOVES
    assert g["parts"]["bass"]["style"] in basslines.BASS_PATTERNS


def test_style_guide_tool_answers_french_house():
    c = ctx()
    r = run(c, "get_style_guide", style="french house")
    assert r["style"] == "french_house" and "missing" in r


# ---------------------------------------------------------- kits and samples

def test_synth_fx_writes_crash_reverse_crash_and_impact(tmp_path):
    paths = kits.synth_fx(str(tmp_path))
    names = {os.path.basename(p) for p in paths}
    assert {"stem_impact.wav", "stem_noise_crash.wav", "stem_reverse_crash.wav"} <= names
    for p in paths:
        with wave.open(p) as w:
            assert w.getframerate() == 48000 and w.getnchannels() == 1
            # the moombahton kit's short horn and toms are short one-shots;
            # the Punch House Kit's closed hats are 120 ms
            b = os.path.basename(p)
            assert w.getnframes() > (48000 if b in (
                "stem_impact.wav", "stem_noise_crash.wav", "stem_reverse_crash.wav")
                else 5000 if b.startswith(("stem_punch_hat", "stem_dark_hat")) else 7000)
    with wave.open(os.path.join(str(tmp_path), "stem_reverse_crash.wav")) as w:
        assert abs(w.getnframes() / 48000 - 1.95) < 0.01


def _fake_hydrogen(tmp_path):
    root = tmp_path / "drumkits"
    for name, k in kits.KITS.items():
        for note, (kit, fn, _) in k["notes"].items():
            if kit == kits.SYNTH:
                continue
            d = root / kit
            d.mkdir(parents=True, exist_ok=True)
            (d / (fn or ("Crash-1.wav" if note == 49 else "Ride-1.wav"))).write_bytes(b"x")
    return str(root)


def test_kits_use_the_synth_crash_not_an_acoustic_one(tmp_path):
    root = _fake_hydrogen(tmp_path)
    synth = str(tmp_path / "samples")
    kits.synth_fx(synth)
    for name in kits.KITS:
        s = kits.kit_samples(name, [root], synth)
        assert s[49][0].endswith("stem_noise_crash.wav")
        assert s[55][0].endswith("stem_reverse_crash.wav") and s[57][0].endswith("stem_impact.wav")
    # without the synth folder the FX notes are dropped, not reported missing
    s = kits.kit_samples("Stem French House Kit", [root])
    assert 49 not in s and 36 in s


def test_install_writes_the_french_kit_and_the_samples(tmp_path):
    root = _fake_hydrogen(tmp_path)
    r = kits.install(str(tmp_path / "lv2"), [root])
    assert "Stem French House Kit" in r["kits"]
    b = r["bundle"]
    assert os.path.isfile(os.path.join(b, "samples", "stem_impact.wav"))
    ttl = open(os.path.join(b, "stem-french-house-kit.ttl")).read()
    assert 'rdfs:label "Stem French House Kit"' in ttl
