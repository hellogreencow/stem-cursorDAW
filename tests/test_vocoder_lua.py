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


# ---- 2026-10-23: a second add_vocoder on the same carrier ----
# Live (8.12 and 9.8) the wiring survives save, quit and reopen. A chat that
# asks for the vocoder again used to stack a second one in series and move
# the voice off the first, silencing the lead.

def plugin_names(b, track):
    return [p["name"] for p in b.get_plugins(track)["plugins"]]


@pytest.mark.parametrize("ardour", VERSIONS)
def test_add_vocoder_twice_leaves_the_wired_vocoder_alone(session, ardour):
    b, ctx = session(ardour, effects=True, plugins=[MONO])
    run(ctx, "add_vocoder", track_id=carrier(ctx), modulator_id="Drums")
    n = len(b.ardour_calls())
    r = run(ctx, "add_vocoder", track_id="Carrier", modulator_id="Drums", character="choir")
    assert r["already_wired"] is True and r["actions"] == []
    assert "nothing changed" in r["note"]
    assert plugin_names(b, "Carrier").count("Calf Vocoder") == 1
    assert route(b.state(), "Drums")["feeds"] == ["SC Carrier/Calf Vocoder 1"]
    later = b.ardour_calls()[n:]
    assert "Route:add_sidechain" not in later and "IO:disconnect_all Drums out" not in later
    # no phantom undo step: one undo takes the vocoder away
    u = run(ctx, "undo")
    assert u["undone"] and "Calf Vocoder" not in plugin_names(b, "Carrier")
    assert route(b.state(), "Drums")["feeds"] == ["Master"]


@pytest.mark.parametrize("ardour", VERSIONS)
def test_add_vocoder_repairs_a_modulator_routed_away_and_undo_puts_it_back(session, ardour):
    b, ctx = session(ardour, effects=True, plugins=[MONO])
    run(ctx, "add_vocoder", track_id=carrier(ctx), modulator_id="Drums")
    run(ctx, "create_bus", name="Music", tracks=["Drums"])   # the voice sent to a bus by mistake
    assert route(b.state(), "Drums")["feeds"] == ["Music"]
    r = run(ctx, "add_vocoder", track_id="Carrier", modulator_id="Drums")
    assert r["repaired"] == ["Drums reconnected to the side-chain", "Drums taken off Music"]
    assert len(r["actions"]) == 1 and "settings" not in r
    assert plugin_names(b, "Carrier").count("Calf Vocoder") == 1
    assert route(b.state(), "Drums")["feeds"] == ["SC Carrier/Calf Vocoder 1"]
    assert r["modulator_pins"] == [0, 1, 2, 2]
    u = run(ctx, "undo")
    assert u["undone"]
    assert route(b.state(), "Drums")["feeds"] == ["Music"]
    assert "Calf Vocoder" in plugin_names(b, "Carrier")


@pytest.mark.parametrize("ardour", VERSIONS)
def test_add_vocoder_refuses_a_second_voice_on_a_carrier_fed_by_another(session, ardour):
    b, ctx = session(ardour, effects=True, plugins=[MONO])
    run(ctx, "add_vocoder", track_id=carrier(ctx), modulator_id="Drums")
    r = registry.execute("add_vocoder", {"track_id": "Carrier", "modulator_id": "Chords"}, ctx)
    assert "already has Calf Vocoder, fed by Drums" in r["error"]
    assert plugin_names(b, "Carrier").count("Calf Vocoder") == 1
    assert route(b.state(), "Drums")["feeds"] == ["SC Carrier/Calf Vocoder 1"]
    assert route(b.state(), "Chords")["feeds"] == ["Master"]
