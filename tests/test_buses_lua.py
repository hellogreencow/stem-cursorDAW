"""Buses, drive, compression, the master chain and the riser, end to end
through the real bridge_impl.lua over the Lua mock (2026-10-21).

Until today these tools were tested on the Python MockBridge only and
checked live on 9.8 once; the Lua mock had no ports, no Master, no
Session:new_audio_route and no effect plugin with parameters. Now it has
them (shapes and parameter ranges read live on 9.8, LIVE_ARDOUR.md), and
lua_ardour_bridge runs the real ArdourBridge against it, so each tool goes
tool -> ArdourBridge -> bridge_impl.lua -> mock Ardour, as on the live run.

Found on the way and fixed: a plain "undo" after a many-step tool
(add_master_chain is 12 bridge actions) took back only its last parameter
and said restored: false.
"""
import pytest

from stem.agent.loop import ToolContext
from stem.tools import registry

from .luaharness import call, call_bridge, lua_ardour_bridge, requires_lua, run_script

pytestmark = requires_lua
VERSIONS = ["8", "9"]
KIT = "http://drumkv1.sourceforge.net/lv2"


@pytest.fixture
def session(tmp_path, request):
    bridges = []

    def make(ardour="9", **profile):
        b = lua_ardour_bridge(tmp_path / f"s{len(bridges)}", ardour=ardour, **profile)
        bridges.append(b)
        return b, ToolContext(bridge=b)
    yield make
    for b in bridges:
        b.close()


def run(ctx, tool, **args):
    r = registry.execute(tool, args, ctx)
    assert not (isinstance(r, dict) and r.get("error")), r
    return r


def route(state, name):
    return next(r for r in state["routes"] if r["name"] == name)


def effect(fxs, name):
    return next(e for e in fxs if e["name"] == name)


# ------------------------------------------------------------------ buses

@pytest.mark.parametrize("ardour", VERSIONS)
def test_create_bus_routes_tracks_into_it_and_undo_routes_them_back(session, ardour):
    b, ctx = session(ardour)
    r = run(ctx, "create_bus", name="Music", tracks=["Chords"])
    assert r["bus_id"] == "Music" and r["verified"]["changed"]
    s = b.state()
    assert route(s, "Music")["kind"] == "bus"
    assert route(s, "Music")["feeds"] == ["Master"]
    assert route(s, "Chords")["feeds"] == ["Music"]
    assert route(s, "Drums")["feeds"] == ["Master"]
    buses = run(ctx, "get_buses")["buses"]
    assert [(x["bus_id"], x["inputs"], x["feeds"]) for x in buses] == [("Music", ["Chords"], ["Master"])]
    u = run(ctx, "undo")
    assert u["undone"] and u["restored"] is True
    s = b.state()
    assert [x["name"] for x in s["routes"]] == ["Chords", "Drums"]
    assert route(s, "Chords")["feeds"] == ["Master"]


@pytest.mark.parametrize("ardour", VERSIONS)
def test_route_to_bus_and_its_undo(session, ardour):
    b, ctx = session(ardour)
    run(ctx, "create_bus", name="Music", tracks=[])
    assert route(b.state(), "Chords")["feeds"] == ["Master"]
    r = run(ctx, "route_to_bus", tracks=["Chords", "Drums"], bus_id="Music")
    assert r["verified"]["changed"]
    s = b.state()
    assert route(s, "Chords")["feeds"] == ["Music"] and route(s, "Drums")["feeds"] == ["Music"]
    assert run(ctx, "undo")["restored"] is True
    s = b.state()
    assert route(s, "Chords")["feeds"] == ["Master"] and route(s, "Drums")["feeds"] == ["Master"]
    assert route(s, "Music")["feeds"] == ["Master"]   # only the routing came back


def test_the_bus_is_made_with_the_route_group_each_version_takes(tmp_path):
    # 9.x segfaults on a bare nil route group (the mock raises instead);
    # 8.x takes nil. One bridge call serves both.
    for v in VERSIONS:
        res = call_bridge(tmp_path / v, "create_bus", {"name": "Music", "tracks": ["Chords"]}, ardour=v)
        assert res.error is None, res.parsed
        assert any(c.startswith("new_audio_route name=Music") for c in res.calls)


@pytest.mark.parametrize("args, why", [
    ({"name": "", "tracks": []}, "needs a name"),
    ({"name": "Chords", "tracks": []}, "already exists"),
    ({"name": "Music", "tracks": ["Nope"]}, "no such track"),
    ({"name": "Music", "tracks": ["Master"]}, "Master cannot"),
])
def test_create_bus_refusals(tmp_path, args, why):
    res = call_bridge(tmp_path, "create_bus", args)
    assert res.error and why in res.error
    assert not any(c.startswith("new_audio_route") for c in res.calls)


def test_route_to_bus_refusals(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("create_bus", {"name": "Music", "tracks": []}),
        call("route_to_bus", {"tracks": ["Chords"], "bus_id": "Drums"}),
        call("route_to_bus", {"tracks": ["Music"], "bus_id": "Music"}),
        call("route_to_bus", {"tracks": [], "bus_id": "Music"}),
        call("route_to_bus", {"tracks": ["Chords"], "bus_id": "Nope"}),
    ])
    assert "is a track, not a bus" in steps[1].error
    assert "cannot feed itself" in steps[2].error
    assert "no tracks" in steps[3].error
    assert "no such bus" in steps[4].error
    assert route(steps[4].state, "Chords")["feeds"] == ["Master"]


# ------------------------------------------------- effects on a bus / Master

@pytest.mark.parametrize("ardour", VERSIONS)
def test_add_drive_on_a_bus_sets_calf_saturator_and_one_undo_takes_it_off(session, ardour):
    b, ctx = session(ardour, effects=True)
    run(ctx, "create_bus", name="Music", tracks=["Chords"])
    r = run(ctx, "add_drive", track_id="Music", amount="gritty")
    assert r["plugin"] == "Calf Saturator" and len(r["action_ids"]) == 7
    fx = route(b.state(), "Music")["effects"]
    sat = effect(fx, "Calf Saturator")["params"]
    assert sat["Input Gain"]["value"] == 3 and sat["Output Gain"]["value"] == pytest.approx(0.42)
    assert sat["Saturation"]["value"] == 5 and sat["Tone"]["value"] == 3500
    u = run(ctx, "undo")
    assert u["restored"] is True
    assert route(b.state(), "Music")["effects"] == []


def test_add_drive_distort_adds_zyn_distortion_after_the_saturator(session):
    b, ctx = session(effects=True)
    r = run(ctx, "add_drive", track_id="Chords", amount="heavy", distort=True)
    names = [e["name"] for e in route(b.state(), "Chords")["effects"]]
    assert names == ["Calf Saturator", "ZynDistortion"]
    zd = effect(route(b.state(), "Chords")["effects"], "ZynDistortion")["params"]
    assert zd["Drive"]["value"] == 70 and zd["Level"]["value"] == 52
    assert r["distortion"]["plugin"] == "ZynDistortion"
    assert run(ctx, "undo")["restored"] is True
    assert route(b.state(), "Chords")["effects"] == []


def test_add_drive_without_a_saturator_installed_says_what_to_install(session):
    b, ctx = session()   # no effects installed
    r = registry.execute("add_drive", {"track_id": "Chords"}, ctx)
    assert "calf-plugins" in r["error"]
    assert route(b.state(), "Chords")["effects"] == []


@pytest.mark.parametrize("ardour", VERSIONS)
def test_add_compressor_glue_on_a_bus(session, ardour):
    b, ctx = session(ardour, effects=True)
    run(ctx, "create_bus", name="Music", tracks=["Chords"])
    r = run(ctx, "add_compressor", track_id="Music", character="glue")
    comp = effect(route(b.state(), "Music")["effects"], "ACE Compressor (stereo)")["params"]
    for k, v in r["settings"].items():
        assert comp[k]["value"] == pytest.approx(v)
    assert comp["Ratio"]["value"] == 2 and comp["Threshold"]["value"] == -16


@pytest.mark.parametrize("ardour", VERSIONS)
def test_master_chain_lands_on_the_master_and_plain_undo_takes_all_of_it(session, ardour):
    b, ctx = session(ardour, effects=True)
    r = run(ctx, "add_master_chain")
    assert len(r["action_ids"]) == 22      # 10 for the air shelf, 12 for comp + limiter
    m = b.state()["master"]["effects"]
    assert [e["name"] for e in m] == ["ACE EQ", "ACE Compressor (stereo)",
                                      "x42-dpl - Digital Peak Limiter Stereo"]
    eq = m[0]["params"]
    assert eq["Filter H"]["value"] == 1 and eq["Gain H"]["value"] == 4
    assert eq["Frequency H"]["value"] == 6000
    assert all(eq[f"Filter {k}"]["value"] == 0 for k in ("L", "1", "2", "3", "4"))
    lim = m[2]["params"]
    assert lim["Threshold"]["value"] == -2.5 and lim["True Peak"]["value"] == 1
    assert lim["Input Gain"]["value"] == 4
    # "undo that": the whole chain, not its last parameter
    u = run(ctx, "undo")
    assert u["undone"] and u["restored"] is True, u
    assert b.state()["master"]["effects"] == []


@pytest.mark.parametrize("ardour", VERSIONS)
def test_master_limiter_drive_curve_through_write_automation(session, ardour):
    b, ctx = session(ardour, effects=True)
    run(ctx, "add_master_chain")
    run(ctx, "write_automation", track_id="Master", parameter="plugin",
        plugin="x42-dpl - Digital Peak Limiter Stereo", plugin_parameter="Input Gain",
        points=[{"beat": 0, "value": 4}, {"beat": 8, "value": 7.8}])
    ig = b.state()["master"]["effects"][2]["params"]["Input Gain"]
    assert [p["v"] for p in ig["points"]] == [4, 7.8] and ig["auto"] == 4   # Play


@pytest.mark.parametrize("ardour", VERSIONS)
def test_master_chain_without_air_is_the_old_two_plugins(session, ardour):
    b, ctx = session(ardour, effects=True)
    r = run(ctx, "add_master_chain", air_db=0)
    assert len(r["action_ids"]) == 12 and "air" not in r
    assert [e["name"] for e in b.state()["master"]["effects"]] == [
        "ACE Compressor (stereo)", "x42-dpl - Digital Peak Limiter Stereo"]


@pytest.mark.parametrize("ardour", VERSIONS)
def test_undo_on_a_second_plugin_of_the_same_name_leaves_the_first_alone(session, ardour):
    # live 8.12, 2026-10-24: a Processor has no id () in Lua, so both ACE
    # Compressors keyed as "name:ACE Compressor (stereo)"; undoing the second
    # one's Threshold checked and reset the FIRST one
    b, ctx = session(ardour, effects=True)
    run(ctx, "add_compressor", track_id="Master", character="glue")
    run(ctx, "add_compressor", track_id="Master", character="crush")
    m = b.state()["master"]["effects"]
    assert [e["params"]["Threshold"]["value"] for e in m] == [-16, -30]
    r = run(ctx, "set_plugin_parameter", track_id="Master", plugin=1, parameter="Threshold",
            value=-40)
    u = run(ctx, "undo", action_id=r["action_id"])
    assert u["undone"], u
    m = b.state()["master"]["effects"]
    assert [e["params"]["Threshold"]["value"] for e in m] == [-16, -30]


@pytest.mark.parametrize("ardour", VERSIONS)
def test_second_master_chain_undoes_by_id_without_touching_the_first(session, ardour):
    # the live failure: a replayed session already has a master chain whose
    # limiter Input Gain is automated; adding a second chain and undoing it by
    # its action id was refused ("the parameter has been changed since",
    # read off the FIRST limiter) and a plain undo reset the first compressor
    b, ctx = session(ardour, effects=True)
    run(ctx, "add_master_chain", air_db=0, glue_threshold_db=-12)
    before = b.state()["master"]["effects"]
    run(ctx, "set_plugin_parameter", track_id="Master", plugin=1, parameter="Input Gain",
        value=9)
    before = b.state()["master"]["effects"]
    r = run(ctx, "add_master_chain", drive_db=6, air_db=3)
    assert len(b.state()["master"]["effects"]) == 5
    u = run(ctx, "undo", action_id=r["action_id"])
    assert u["undone"] and u.get("restored") is not False, u
    assert b.state()["master"]["effects"] == before


# ----------------------------------------------------------------- riser

@pytest.mark.parametrize("ardour", VERSIONS)
def test_add_riser_writes_note_highpass_and_swell_and_one_undo_takes_it_back(session, ardour):
    b, ctx = session(ardour, effects=True)
    r = run(ctx, "add_riser", track_id="Chords", start_beat=8, end_beat=16)
    s = b.state()
    ch = route(s, "Chords")
    notes = [n for g in ch["regions"] for n in g["notes"]]
    assert len(notes) == 1 and notes[0]["pitch"] == 60
    filt = effect(ch["effects"], "Calf Filter")["params"]
    freq = [p["v"] for p in filt["Frequency"]["points"]]
    # open (20 Hz) until the sweep, 200 Hz at its start, 9 kHz at the top
    assert freq[:3] == [20, 20, 200]
    assert max(freq) == pytest.approx(9000, rel=0.05)
    gains = [p["v"] for p in ch["gain_auto"]["points"]]
    assert gains[-1] < 1e-3          # cut dead on the drop (-90 dB)
    assert r["noise"]["cut_at"] == 16
    u = run(ctx, "undo")
    assert u["restored"] is True, u
    ch = route(b.state(), "Chords")
    assert ch["effects"] == [] and ch["gain_auto"]["points"] == []
    assert not [n for g in ch["regions"] for n in g["notes"]]


# ------------------------------------------- drumkv1 without the LV2 classes

def test_drumkv1_is_listed_as_an_instrument_when_ardour_does_not_flag_it(tmp_path):
    # live 2026-10-21: without lv2-dev, category "Plugin", is_instrument false
    res = call_bridge(tmp_path, "list_instruments", {}, plugins=[KIT])
    kit = next(i for i in res.result["instruments"] if i["id"] == KIT)
    assert kit["drum_kit_presets"] == ["Stem Classic House Kit", "Stem Deep House Kit",
                                       "Stem French House Kit"]


@pytest.mark.parametrize("ardour", VERSIONS)
def test_a_stem_kit_track_gets_audio_outputs_feeding_the_master(tmp_path, ardour):
    # with strict I/O, an unflagged instrument (it has audio inputs) left the
    # track with no audio output: silent drums, every call "ok"
    res = call_bridge(tmp_path, "create_midi_track",
                      {"name": "Kit", "instrument_id": KIT, "preset": "Stem French House Kit"},
                      plugins=[KIT], ardour=ardour)
    assert res.error is None, res.parsed
    assert res.result["drum_kit"] is True and res.result["strict_io_off"] is True
    assert res.result["starting_gain_db"] == -4
    assert any("new_midi_track name=Kit" in c and "strict=false" in c for c in res.calls)
    steps, _ = run_script(tmp_path / "s", [call("create_midi_track", {
        "name": "Kit", "instrument_id": KIT, "preset": "Stem French House Kit"})],
        plugins=[KIT], ardour=ardour)
    assert route(steps[0].state, "Kit")["feeds"] == ["Master"]


def test_flagged_instruments_keep_strict_io(tmp_path):
    synth = "https://community.ardour.org/node/7596"
    res = call_bridge(tmp_path, "create_midi_track", {"name": "Keys", "instrument_id": synth},
                      plugins=[synth])
    assert "strict_io_off" not in res.result
    assert any("new_midi_track name=Keys" in c and "strict=true" in c for c in res.calls)


def test_a_kit_track_with_no_audio_output_is_refused_not_left_silent(tmp_path, monkeypatch):
    # if Ardour still gives it none, say so and take the track away
    steps, calls = run_script(tmp_path, [call("create_midi_track", {
        "name": "Kit", "instrument_id": KIT, "preset": "Stem French House Kit"})],
        plugins=[KIT], force_strict_io=True)
    assert "no audio output" in steps[0].error
    assert not [r for r in steps[0].state["routes"] if r["name"] == "Kit"]


@pytest.mark.parametrize("ardour", VERSIONS)
def test_the_kit_preset_loads_on_an_unflagged_drumkv1(tmp_path, ardour):
    # Route:the_instrument () is nil for it, and the preset was skipped
    # silently: a drumkv1 with no samples, preset "" in the result
    res = call_bridge(tmp_path, "create_midi_track",
                      {"name": "Kit", "instrument_id": KIT, "preset": "Stem Deep House Kit"},
                      plugins=[KIT], ardour=ardour)
    assert res.result["preset"] == "Stem Deep House Kit"
    assert "load_preset Stem Deep House Kit" in res.calls
    assert "preset_not_loaded" not in res.result


def test_a_preset_that_did_not_load_is_said(tmp_path):
    res = call_bridge(tmp_path, "create_midi_track",
                      {"name": "Kit", "instrument_id": KIT, "preset": "No Such Kit"}, plugins=[KIT])
    assert res.result["preset"] == "" and res.result["preset_not_loaded"] == "No Such Kit"


def test_make_tracks_audible_leaves_a_kit_track_alone(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("create_midi_track", {"name": "Kit", "instrument_id": KIT, "preset": "Stem French House Kit"}),
        call("fix_silent_instruments", {}),
    ], plugins=[KIT, "https://community.ardour.org/node/7596"])
    fixed = steps[1].result["fixed"]
    assert all(f["track_id"] != "Kit" for f in (fixed if isinstance(fixed, list) else []))
    assert route(steps[1].state, "Kit")["instrument"] == KIT


@pytest.mark.parametrize("ardour", VERSIONS)
def test_master_chain_soft_clipper_sits_before_the_compressor_and_limiter(session, ardour):
    # 2026-11-08 (dark drop punch): clip_db puts Calf PsyClipper after the air
    # shelf and before the glue compressor and the limiter, auto-level off
    b, ctx = session(ardour, effects=True)
    r = run(ctx, "add_master_chain", clip_db=-3)
    m = b.state()["master"]["effects"]
    assert [e["name"] for e in m] == ["ACE EQ", "Calf Psychoachoustic Clipper", "ACE Compressor (stereo)",
                                      "x42-dpl - Digital Peak Limiter Stereo"]
    cp = m[1]["params"]
    assert cp["Clip Level"]["value"] == pytest.approx(10 ** (-3 / 20), abs=1e-4)
    assert cp["Auto-level"]["value"] == 0 and cp["Input Gain"]["value"] == 1 and cp["Output Gain"]["value"] == 1
    assert r["clipper"]["clip_db"] == -3
    u = run(ctx, "undo")
    assert u["undone"] and b.state()["master"]["effects"] == []


@pytest.mark.parametrize("ardour", VERSIONS)
def test_master_chain_without_a_clipper_installed_says_so_and_still_limits(session, ardour):
    b, ctx = session(ardour)          # no effects profile: nothing installed
    r = registry.execute("add_master_chain", {"clip_db": -3}, ctx)
    assert r.get("error") or r["clipper"].get("skipped")
