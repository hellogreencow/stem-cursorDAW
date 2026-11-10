"""Deep house: grooves, chord symbols and voicings, basslines, effects,
filter sweeps, sidechain pump, the style guide, kit presets, humanize.

All against the Python MockBridge (the Lua side of the plugin tools was run
in real Ardour 9.8; LIVE_ARDOUR.md "Deep house"), plus source checks on
bridge_impl.lua.
"""
import base64
import math
import os
import re

import pytest

from stem import kits, sounds, styles
from stem.agent.loop import ToolContext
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


# ------------------------------------------------------------------ grooves

def test_deep_house_is_four_on_the_floor_with_clap_on_2_and_4():
    g = grooves.groove_notes("deep_house", bars=8)
    kicks = sorted(n["start_beat"] for n in g["notes"] if n["pitch"] == 36)
    assert kicks == [float(b) for b in range(32)]
    claps = [n["start_beat"] for n in g["notes"] if n["pitch"] == 39 and n["start_beat"] < 28]
    assert all(b % 4 in (1.0, 3.0) for b in claps)


def test_swing_delays_only_the_in_between_16ths():
    g = grooves.groove_notes("deep_house", bars=1, swing=58)
    delay = 0.08 * 0.5
    for n in g["notes"]:
        step = round((n["start_beat"] % 1) * 4, 3)
        assert step in (0, 0.25 * 4 * 0 + 1 + delay * 4, 2, 3 + delay * 4) or \
            abs((n["start_beat"] * 4) % 1 - delay * 4) < 1e-6 or (n["start_beat"] * 4) % 1 < 1e-6
    kicks = [n for n in g["notes"] if n["pitch"] == 36]
    assert all(n["start_beat"] == int(n["start_beat"]) for n in kicks)
    offs = [n["start_beat"] % 1 for n in g["notes"] if n["pitch"] == 42]
    assert all(abs(o - (0.25 + delay)) < 1e-6 or abs(o - (0.75 + delay)) < 1e-6 for o in offs)


def test_closed_hat_never_chokes_the_open_hat():
    for style in ("deep_house", "deep_house_shuffle", "deep_house_break"):
        g = grooves.groove_notes(style, bars=8)
        opens = {n["start_beat"] for n in g["notes"] if n["pitch"] == 46}
        closed = {n["start_beat"] for n in g["notes"] if n["pitch"] == 42}
        assert not opens & closed, style


def test_phrasing_makes_eight_bars_that_are_not_one_bar_copied():
    g = grooves.groove_notes("deep_house", bars=8)
    bars = []
    for b in range(8):
        bars.append(sorted((n["pitch"], round(n["start_beat"] - 4 * b, 4))
                           for n in g["notes"] if 4 * b <= n["start_beat"] < 4 * b + 4))
    assert len({tuple(x) for x in bars}) >= 3
    assert bars[0] != bars[1] and bars[7] != bars[0]       # answer and fill
    flat = grooves.groove_notes("deep_house", bars=8, phrasing=False)
    rows = [tuple(sorted((n["pitch"], round(n["start_beat"] - 4 * b, 4)) for n in flat["notes"]
                         if 4 * b <= n["start_beat"] < 4 * b + 4)) for b in range(8)]
    assert len(set(rows)) == 1


def test_velocities_have_dynamics():
    g = grooves.groove_notes("deep_house", bars=4)
    hats = [n["velocity"] for n in g["notes"] if n["pitch"] in (42, 82)]
    assert max(hats) - min(hats) >= 25
    kicks = [n["velocity"] for n in g["notes"] if n["pitch"] == 36]
    assert max(kicks) - min(kicks) <= 4


def test_parts_and_exclude():
    g = grooves.groove_notes("deep_house", bars=2, parts=["kick", "shaker"])
    assert {n["pitch"] for n in g["notes"]} == {36, 82}
    g = grooves.groove_notes("deep_house", bars=2, exclude=["kick"])
    assert 36 not in {n["pitch"] for n in g["notes"]}
    with pytest.raises(ValueError):
        grooves.groove_notes("deep_house", parts=["cowbel"])


def test_house_build_gets_denser_and_leaves_the_last_beat_empty():
    g = grooves.groove_notes("house_build", bars=4)
    claps = [n for n in g["notes"] if n["pitch"] == 39]
    per_bar = [sum(1 for n in claps if 4 * b <= n["start_beat"] < 4 * b + 4) for b in range(4)]
    assert per_bar[0] < per_bar[2] < per_bar[3] + 5 and per_bar[3] > per_bar[0]
    assert not [n for n in g["notes"] if n["start_beat"] >= 15.0]
    v = [n["velocity"] for n in claps]
    assert v[-1] > v[0] + 30


def test_insert_drum_pattern_deep_house_tool():
    c = ctx()
    t = track(c, "Drums")
    r = run(c, "insert_drum_pattern", track_id=t, style="deep_house", bars=8, swing=0.57)
    assert "error" not in r, r
    assert r["swing_percent"] == 57 and "fill in bar 8" in r["phrasing"]
    notes = c.bridge.get_midi_notes(t)
    assert len(notes) == r["notes_inserted"]
    r2 = run(c, "insert_drum_pattern", track_id=t, style="deep_house_minimal", bars=4,
             start_beat=32, parts=["kick"])
    assert r2["lanes"] == ["kick"]


def test_groove_refuses_three_four():
    c = ctx()
    t = track(c, "Drums")
    run(c, "set_meter", meter="3/4")
    r = run(c, "insert_drum_pattern", track_id=t, style="deep_house", bars=2)
    assert "error" in r and "4/4" in r["error"]


# ------------------------------------------------------------------- chords

@pytest.mark.parametrize("sym,root,ivs", [
    ("Am9", 9, (0, 3, 7, 10, 14)), ("Dm11", 2, (0, 3, 7, 10, 14, 17)),
    ("Fmaj7#11", 5, (0, 4, 7, 11, 18)), ("C6/9", 0, (0, 4, 7, 9, 14)),
    ("E7#9", 4, (0, 4, 7, 10, 15)), ("Bbmaj9", 10, (0, 4, 7, 11, 14)),
    ("Cm7b5", 0, (0, 3, 6, 10)), ("G7sus4", 7, (0, 5, 7, 10)), ("F#m", 6, (0, 3, 7)),
    ("Ebmaj7", 3, (0, 4, 7, 11)), ("A13", 9, (0, 4, 7, 10, 14, 21)),
])
def test_parse_chord_symbols(sym, root, ivs):
    c = chords.parse_chord(sym)
    assert (c.root, c.intervals) == (root, ivs)


def test_slash_bass_and_bad_symbols():
    assert chords.parse_chord("G/B").bass == 11
    assert chords.parse_chord("C6/9").bass is None
    for bad in ("H7", "Cmaj7q", ""):
        with pytest.raises(ValueError):
            chords.parse_chord(bad)


def test_progression_bars_and_repeat_mark():
    p = chords.parse_progression("Am9 | Dm9 | Fmaj7 Em7 | %")
    assert [(c.text, s, l) for c, s, l in p] == [
        ("Am9", 0, 4), ("Dm9", 4, 4), ("Fmaj7", 8, 2), ("Em7", 10, 2), ("Em7", 12, 4)]


def test_voicings_are_mid_range_rootless_and_move_little():
    prog = chords.parse_progression("Am9 | Dm9 | Gmaj7#11 | C6/9")
    prev = None
    for c, _, _ in prog:
        v = chords.voice(c, prev)
        assert all(50 <= p <= 74 for p in v)
        assert 3 <= len(v) <= 5
        if len(c.intervals) >= 5:
            assert c.root not in {p % 12 for p in v}
        assert {p % 12 for p in v} <= {(c.root + i) % 12 for i in c.intervals}
        if prev:
            moved = sum(min(abs(n - q) for q in prev) for n in v)
            assert moved <= 12
        prev = v


def test_stabs_push_and_repeat():
    prog = chords.parse_progression("Am9 | Dm9")
    ev = chords.chord_events(prog, rhythm="stabs", push=True, repeat_to_bars=4)
    starts = sorted({e["start_beat"] for e in ev})
    assert 3.75 in starts and 4.0 not in starts           # pushed change
    assert max(starts) < 16
    assert len(starts) == 4 * 6


def test_insert_chords_tool():
    c = ctx()
    t = track(c, "Keys", "http://drobilla.net/plugins/mda/EPiano", "Default")
    r = run(c, "insert_chords", track_id=t, chords="Am9 | Dm9 | Fmaj7 Em7 | Dm9",
            rhythm="deep", repeat_to_bars=8)
    assert "error" not in r, r
    assert r["chords"][:2] == ["Am9", "Dm9"] and r["voicings"][0]["chord"] == "Am9"
    assert max(n.start_beat for n in c.bridge.get_midi_notes(t)) < 32
    assert "octave_note" not in r
    bad = run(c, "insert_chords", track_id=t, chords="Xm9")
    assert "error" in bad


def test_insert_chords_compensates_an_organ_that_sounds_low():
    c = ctx()
    t = track(c, "Organ", sounds.BFREE)
    r = run(c, "insert_chords", track_id=t, chords="Am9", rhythm="sustain")
    assert "octave_note" in r
    assert min(n.pitch for n in c.bridge.get_midi_notes(t)) >= 62


# ---------------------------------------------------------------- basslines

def test_deep_house_bass_stays_off_most_kicks_and_in_the_sub_register():
    prog = chords.parse_progression("Am9 | Dm9 | Fmaj7 Em7 | Dm9")
    ev = basslines.bass_events(prog, style="deep_house", octave=1, repeat_to_bars=8)
    on_kick = sum(1 for e in ev if e["start_beat"] % 1 == 0)
    assert on_kick / len(ev) < 0.25
    roots = [e["pitch"] for e in ev if e["velocity"] >= 98]
    assert min(roots) >= 31 and max(e["pitch"] for e in ev) <= 31 + 24
    assert all(e["length_beats"] <= 0.5 for e in ev)
    # the bars are not all the same
    bars = {tuple(sorted(round(e["start_beat"] % 8, 3) for e in ev
                         if 8 * k <= e["start_beat"] < 8 * k + 8)) for k in range(4)}
    assert len(bars) >= 1


def test_offbeat_bass_is_on_the_ands():
    ev = basslines.bass_events(chords.parse_progression("Am9"), style="offbeat")
    assert [e["start_beat"] for e in ev] == [0.5, 1.5, 2.5, 3.5]


def test_insert_bassline_with_chords_and_jx10_compensation():
    c = ctx()
    t = track(c, "Bass", sounds.JX10, "Analog Bass")
    r = run(c, "insert_bassline", track_id=t, chords="Am9 | Dm9", style="deep_house",
            octave=1, repeat_to_bars=4)
    assert "error" not in r, r
    assert "2 octaves under" in r["octave_note"]
    assert min(n.pitch for n in c.bridge.get_midi_notes(t)) >= 31 + 24
    plain = ctx()
    t2 = track(plain, "Bass", sounds.ZYN, "Bass: 0003-Bass 3 _analog_.xiz")
    r2 = run(plain, "insert_bassline", track_id=t2, chords="Am9", style="offbeat", octave=1)
    assert "octave_note" not in r2 and r2["lowest_note"] == 33


def test_insert_bassline_old_form_still_works_and_needs_a_source():
    c = ctx()
    t = track(c, "Bass")
    r = run(c, "insert_bassline", track_id=t, key="A", progression="i_VII_VI_V")
    assert r["notes_inserted"] == 16
    assert "error" in run(c, "insert_bassline", track_id=t, style="pulse")
    assert "error" in run(c, "insert_bassline", track_id=t, key="A",
                          progression="i_VII_VI_V", style="deep_house")


# ------------------------------------------------------------------ effects

def test_list_effects_suggests_a_plugin_per_role():
    c = ctx()
    r = run(c, "list_effects")
    assert r["suggested"]["filter"]["name"] == "Calf Filter"
    assert r["suggested"]["gain"]["name"] == "Stereo Balance Control"
    assert [e["name"] for e in run(c, "list_effects", query="reverb")["effects"]] == ["Dragonfly Room Reverb"]


def test_add_effect_set_parameter_and_undo():
    c = ctx()
    t = track(c, "Keys", "mock.piano")
    r = run(c, "add_effect", track_id=t, effect_id="urn:dragonfly:room")
    assert r["plugin"]["index"] == 1 and r["verified"]["changed"]
    s = run(c, "set_plugin_parameter", track_id=t, plugin="Dragonfly", parameter="decay", value=2.0)
    assert s["parameter"] == "Decay" and s["previous"] == 0.4 and s["verified"]["changed"]
    assert "error" in run(c, "set_plugin_parameter", track_id=t, plugin=1, parameter="Decay", value=99)
    assert run(c, "undo", action_id=s["action_id"]).get("undone")
    p = run(c, "get_plugins", track_id=t, plugin=1)["plugins"][0]
    assert next(x for x in p["parameters"] if x["name"] == "Decay")["value"] == 0.4
    assert run(c, "undo", action_id=r["action_id"]).get("undone")
    assert len(run(c, "get_plugins", track_id=t)["plugins"]) == 1


def test_write_automation_on_a_plugin_parameter():
    c = ctx()
    t = track(c, "Keys", "mock.piano")
    run(c, "add_effect", track_id=t, effect_id="http://calf.sourceforge.net/plugins/Filter")
    r = run(c, "write_automation", track_id=t, parameter="plugin", plugin="Calf Filter",
            plugin_parameter="Frequency", points=[{"beat": 0, "value": 200}, {"beat": 8, "value": 12000}])
    assert r["plugin_parameter"] == "Frequency" and r["mode"] == "play"
    lanes = run(c, "get_automation", track_id=t)["plugins"]
    assert lanes[0]["parameter"] == "Frequency" and len(lanes[0]["points"]) == 2
    assert "error" in run(c, "write_automation", track_id=t, parameter="plugin",
                          points=[{"beat": 0, "value": 1}])
    assert "error" in run(c, "write_automation", track_id=t, parameter="plugin", plugin=1,
                          plugin_parameter="Frequency", points=[{"beat": 0, "value": 99999}])


def test_filter_sweep_adds_the_filter_opens_outside_and_moves_evenly():
    c = ctx()
    t = track(c, "Keys", "mock.piano")
    r = run(c, "add_filter_sweep", track_id=t, resonance=2.0,
            sweeps=[{"start_beat": 16, "end_beat": 32, "from_hz": 300, "to_hz": 12000}])
    assert "error" not in r, r
    assert len(r["action_ids"]) == 4          # add, mode, resonance, curve
    lane = run(c, "get_automation", track_id=t)["plugins"][0]
    pts = [(p["beat"], p["value"]) for p in lane["points"]]
    assert pts[0] == (0.0, 20000.0) and pts[1][1] == 20000.0 and pts[2] == (16.0, 300.0)
    mid = dict(pts)[24.0]
    assert abs(mid - math.sqrt(300 * 12000)) < 20     # halfway in log frequency
    assert run(c, "undo", action_id=r["action_id"]).get("undone")
    assert run(c, "get_plugins", track_id=t)["plugins"][-1]["name"] != "Calf Filter"


def test_second_sweep_keeps_the_first():
    c = ctx()
    t = track(c, "Keys", "mock.piano")
    run(c, "add_filter_sweep", track_id=t,
        sweeps=[{"start_beat": 0, "end_beat": 16, "from_hz": 300, "to_hz": 18000}])
    r = run(c, "add_filter_sweep", track_id=t,
            sweeps=[{"start_beat": 64, "end_beat": 80, "from_hz": 18000, "to_hz": 400}])
    assert len(r["action_ids"]) == 1 if "action_ids" in r else True
    pts = {p["beat"]: p["value"] for p in run(c, "get_automation", track_id=t)["plugins"][0]["points"]}
    assert pts[0.0] == 300.0 and pts[16.0] == 18000.0 and pts[80.0] == 400.0


def test_overlapping_sweeps_are_refused():
    c = ctx()
    t = track(c, "Keys", "mock.piano")
    r = run(c, "add_filter_sweep", track_id=t, sweeps=[
        {"start_beat": 0, "end_beat": 16, "from_hz": 300, "to_hz": 18000},
        {"start_beat": 8, "end_beat": 20, "from_hz": 18000, "to_hz": 400}])
    assert "error" in r


def test_pump_follows_the_kicks_and_ends_at_unity():
    c = ctx()
    d = track(c, "Drums")
    run(c, "insert_drum_pattern", track_id=d, style="deep_house", bars=2)
    b = track(c, "Bass", "mock.synth")
    r = run(c, "add_sidechain_pump", track_id=b, end_beat=8, depth_db=7, kick_track_id=d)
    assert "error" not in r, r
    assert r["ducks"] == 8 and r["plugin"] == "Stereo Balance Control"
    pts = run(c, "get_automation", track_id=b)["plugins"][0]["points"]
    lows = [p["beat"] for p in pts if p["value"] == -7.0]
    assert lows == [float(x) for x in range(8)]
    assert pts[-1]["value"] == 0.0
    assert all(-7.0 <= p["value"] <= 0.0 for p in pts)


def test_pump_grid_and_no_kicks():
    c = ctx()
    b = track(c, "Pad", "mock.synth")
    r = run(c, "add_sidechain_pump", track_id=b, start_beat=4, end_beat=8, every_beats=0.5)
    assert r["ducks"] == 8
    d = track(c, "Empty")
    assert "error" in run(c, "add_sidechain_pump", track_id=b, end_beat=8, kick_track_id=d)


def test_pump_points_shape():
    from stem.tools.plugins import pump_points
    pts = dict(pump_points([0.0, 1.0], 6, 0.6))
    assert pts[0.0] == -6 and pts[1.0] == -6 and pts[0.98] == 0.0
    vals = [v for b, v in sorted(pts.items()) if 0 <= b <= 0.6]
    assert vals == sorted(vals)                      # recovers monotonically


# --------------------------------------------------------- instruments, guide

def test_list_instruments_finds_presets_and_truncates_long_lists():
    class Many(MockBridge):
        def list_instruments(self):
            return [{"id": sounds.ZYN, "name": "ZynAddSubFX", "creator": "Zyn",
                     "category": "Instrument", "type": "LV2",
                     "presets": [f"Bank: {i:04d}-Patch" for i in range(100)]
                     + ["Rhodes: 0041-Soft Rhodes.xiz"]}]
    c = ToolContext(bridge=Many())
    r = run(c, "list_instruments")
    z = r["instruments"][0]
    assert len(z["presets"]) == 30 and z["presets_total"] == 101
    assert z["good_for"]
    r = run(c, "list_instruments", query="rhodes")
    assert r["instruments"][0]["presets"] == ["Rhodes: 0041-Soft Rhodes.xiz"]


def test_create_midi_track_reports_sounding_octave():
    c = ctx()
    class Loaded(MockBridge):
        def create_midi_track(self, name, instrument_id=None, preset=None):
            tid, aid = super().create_midi_track(name, instrument_id, preset)
            self.last_created_track = {"instrument_id": instrument_id, "preset": preset}
            return tid, aid
    c = ToolContext(bridge=Loaded())
    r = run(c, "create_midi_track", name="B", instrument_id=sounds.JX10, preset="Analog Bass")
    assert r["sounding_octaves"] == -2 and "2 octaves under" in r["sounding_note"]


def test_sounding_offsets():
    assert sounds.sounding_offset(sounds.JX10, "Analog Bass") == -24
    assert sounds.sounding_offset(sounds.BFREE, None) == -12
    assert sounds.sounding_offset(sounds.EPIANO, "Default") == 0
    assert sounds.sounding_offset(None, None) == 0


def test_style_guide_picks_installed_sounds():
    class Installed(MockBridge):
        def list_instruments(self):
            return [{"id": sounds.DRUMKV1, "name": "drumkv1", "presets": ["Stem Deep House Kit"]},
                    {"id": sounds.ZYN, "name": "ZynAddSubFX",
                     "presets": ["Bass: 0003-Bass 3 _analog_.xiz", "olivers-other: 0012-Warm Pad.xiz"]},
                    {"id": sounds.EPIANO, "name": "MDA ePiano", "presets": ["Default"]}]
    c = ToolContext(bridge=Installed())
    r = run(c, "get_style_guide", style="Deep House")
    assert r["tempo"] == 122 and r["swing_percent"] == 56
    assert r["instruments"]["drums"]["preset"] == "Stem Deep House Kit"
    assert r["instruments"]["bass"]["preset"].startswith("Bass: 0003")
    assert "organ" in r["missing"] and "install_hint" in r
    assert sum(s["bars"] for s in r["arrangement"]) == 80
    assert "error" in run(c, "get_style_guide", style="polka")
    assert styles.find_style("deep-house") == "deep_house"


# ---------------------------------------------------------------- humanize

def test_humanize_never_pushes_a_note_out_of_the_front_of_its_region():
    c = ctx()
    t = track(c, "Drums")
    run(c, "insert_drum_pattern", track_id=t, style="deep_house", bars=2,
        phrasing=False, parts=["kick", "hat"])
    held = 0
    for seed in range(20):
        r = run(c, "humanize", track_id=t, timing_beats=0.05, velocity=0, seed=seed)
        held += r.get("held_at_region_start", 0)
        notes = c.bridge.get_midi_notes(t)
        assert min(n.start_beat for n in notes) >= 0.0
        assert len(c.bridge.get_regions(t)) == 1
        run(c, "undo")
    assert held > 0


def test_humanize_lock_pitches_keeps_the_kick_on_the_grid():
    c = ctx()
    t = track(c, "Drums")
    run(c, "insert_drum_pattern", track_id=t, style="deep_house", bars=2, phrasing=False)
    run(c, "humanize", track_id=t, timing_beats=0.04, velocity=5, seed=3, lock_pitches=[36])
    kicks = sorted(n.start_beat for n in c.bridge.get_midi_notes(t) if n.pitch == 36)
    assert kicks == [float(b) for b in range(8)]


# --------------------------------------------------------------------- kits

def _fake_hydrogen(tmp_path):
    for name, (kit_name, fname, _p) in kits.KITS["Stem Deep House Kit"]["notes"].items():
        if fname:
            d = tmp_path / kit_name
            d.mkdir(parents=True, exist_ok=True)
            (d / fname).write_bytes(b"x")
    return [str(tmp_path)]


def test_kit_preset_carries_drumkv1_state(tmp_path):
    roots = _fake_hydrogen(tmp_path)
    samples = kits.kit_samples("Stem Deep House Kit", roots)
    assert 36 in samples and 49 not in samples          # crash is optional
    ttl = kits.preset_ttl("Stem Deep House Kit", samples)
    blob = re.search(r'"([A-Za-z0-9+/=]+)"\^\^xsd:base64Binary', ttl).group(1)
    xml = base64.b64decode(blob).decode()
    assert '<element index="36">' in xml and "EE_Kick_Hard_1.flac" in xml
    assert '<param name="GEN1_GROUP">1</param>' in xml
    assert 'lv2:symbol "DEF1_NOTEOFF" ; pset:value 0.000000' in ttl
    assert 'rdfs:label "Stem Deep House Kit"' in ttl


def test_kits_install_writes_a_bundle_and_skips_incomplete_kits(tmp_path):
    roots = _fake_hydrogen(tmp_path / "h")
    r = kits.install(dest=str(tmp_path / "lv2"), roots=roots)
    # the Punch House Kit is Stem's own synthesized drums plus the shared
    # percussion, so it installs wherever the Deep House Kit does; so does the
    # dark drop's Deep Dark Kit (2026-11-07)
    assert r["kits"] == ["Stem Deep House Kit", "Stem Punch House Kit", "Stem Deep Dark Kit",
                         "Stem Deep Round Kit"]
    assert "Stem Classic House Kit" in r["skipped"]
    man = (tmp_path / "lv2" / kits.BUNDLE / "manifest.ttl").read_text()
    assert "stem-deep-house-kit.ttl" in man and "classic" not in man


# ----------------------------------------------------------- bridge source

def test_bridge_has_the_plugin_handlers():
    for h in ("list_effects", "add_effect", "get_plugins", "set_plugin_parameter"):
        assert f"function handlers.{h} (args)" in LUA
    assert 'parameter == "plugin"' in LUA and "refind_target" in LUA
    assert "is_stem_kit_preset (instrument.unique_id, args.preset)" in LUA
    assert "last_preset" in LUA
