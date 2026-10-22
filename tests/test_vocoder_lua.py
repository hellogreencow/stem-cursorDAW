"""add_vocoder end to end through the real bridge_impl.lua over the Lua mock
(2026-10-22): tool -> ArdourBridge -> bridge_impl.lua -> mock Ardour, with
the plugin-insert shapes live 8.12 and 9.8 have for Calf Vocoder (four
audio inputs, the modulator pins unmapped, a side-chain IO from
Route:add_sidechain, set_input_map ignoring a pin mapped past the buffers).
"""
import pytest

from stem.agent.loop import ToolContext
from stem.tools import registry

from .luaharness import lua_ardour_bridge, requires_lua

pytestmark = requires_lua
VERSIONS = ["8", "9"]
MONO = "http://calf.sourceforge.net/plugins/Monosynth"


def carrier(ctx):
    run(ctx, "create_midi_track", name="Carrier", instrument_id=MONO)
    return "Carrier"


@pytest.fixture
def session(tmp_path):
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


@pytest.mark.parametrize("ardour", VERSIONS)
def test_add_vocoder_maps_the_modulator_pins_and_moves_the_modulator(session, ardour):
    b, ctx = session(ardour, effects=True, plugins=[MONO])
    r = run(ctx, "add_vocoder", track_id=carrier(ctx), modulator_id="Drums")
    assert r["plugin"]["name"] == "Calf Vocoder"
    # a MIDI track's synth delivers two channels, so the side-chain is buffer 2
    assert r["modulator_pins"] == [0, 1, 2, 2]
    assert r["sidechain_port"] == "SC Carrier/Calf Vocoder 1/audio_in 1"
    assert r["modulator_feeds"] == ["SC Carrier/Calf Vocoder 1"]
    assert r["modulator_fed_before"] == ["Master"]
    assert route(b.state(), "Drums")["feeds"] == ["SC Carrier/Calf Vocoder 1"]
    assert r["settings"]["Bands"] == 3 and r["settings"]["Out"] == 0.35
    calls = b.ardour_calls()
    assert "Route:add_sidechain" in calls and "PluginInsert:set_input_map" in calls


@pytest.mark.parametrize("ardour", VERSIONS)
def test_one_undo_removes_the_vocoder_and_its_settings_and_rewires_the_modulator(session, ardour):
    b, ctx = session(ardour, effects=True, plugins=[MONO])
    run(ctx, "add_vocoder", track_id=carrier(ctx), modulator_id="Drums")
    u = run(ctx, "undo")
    assert u["undone"] and u["restored"] is True
    assert route(b.state(), "Drums")["feeds"] == ["Master"]
    names = [p["name"] for p in b.get_plugins("Carrier")["plugins"]]
    assert len(names) == 1 and "Calf Vocoder" not in names


@pytest.mark.parametrize("ardour", VERSIONS)
def test_a_carrier_with_no_audio_is_refused_and_left_as_it_was(session, ardour):
    # a MIDI track with no instrument delivers no audio at the vocoder
    b, ctx = session(ardour, effects=True)
    r = registry.execute("add_vocoder", {"track_id": "Chords", "modulator_id": "Drums"}, ctx)
    assert "has no audio to vocode" in r["error"]
    assert "Calf Vocoder" not in [p["name"] for p in b.get_plugins("Chords")["plugins"]]
    assert route(b.state(), "Drums")["feeds"] == ["Master"]


@pytest.mark.parametrize("ardour", VERSIONS)
def test_add_vocoder_without_the_plugin_says_so_and_changes_nothing(session, ardour):
    b, ctx = session(ardour)          # no effect plugins installed
    r = registry.execute("add_vocoder", {"track_id": "Chords", "modulator_id": "Drums"}, ctx)
    assert "no vocoder plugin is installed" in r["error"]
    assert route(b.state(), "Drums")["feeds"] == ["Master"]


def test_add_vocoder_refuses_the_same_track_and_the_master(session):
    b, ctx = session("9", effects=True)
    r = registry.execute("add_vocoder", {"track_id": "Chords", "modulator_id": "Chords"}, ctx)
    assert "must be different" in r["error"]
    r = registry.execute("add_vocoder", {"track_id": "Chords", "modulator_id": "Master"}, ctx)
    assert "Master" in r["error"]
    assert "Calf Vocoder" not in [p["name"] for p in b.get_plugins("Chords")["plugins"]]
