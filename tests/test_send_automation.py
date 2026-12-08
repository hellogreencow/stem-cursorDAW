"""Send-level automation (write_automation parameter="send"), 2026-10-26.

The level of a track's aux send to a bus gets a curve like the fader does:
the classic reverb or delay "throw" on the last beat before a drop. Live on
stock 8.12 and 9.8 the send's gain control carries its own automation list
(LIVE_ARDOUR.md, 2026-10-26). An aux send's pan has no lane Stem can reach
(it follows the track's pan), so send_pan is refused with the reason.

Checked through the real bridge_impl.lua over the Lua mock and through the
Python MockBridge, the way the agent calls the tool.
"""
import pytest

from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.tools import registry

from .luaharness import lua_ardour_bridge, requires_lua

VERSIONS = ["8", "9"]
THROW = [{"beat": 12, "value": -40}, {"beat": 15, "value": -40},
         {"beat": 15.5, "value": 0}, {"beat": 16, "value": -40}]


def run(ctx, tool, **args):
    r = registry.execute(tool, args, ctx)
    assert not (isinstance(r, dict) and r.get("error")), r
    return r


def fails(ctx, tool, **args):
    r = registry.execute(tool, args, ctx)
    assert isinstance(r, dict) and r.get("error"), r
    return r["error"]


@pytest.fixture
def lua(tmp_path):
    bridges = []

    def make(ardour="9"):
        b = lua_ardour_bridge(tmp_path / f"s{len(bridges)}", ardour=ardour)
        bridges.append(b)
        return b, ToolContext(bridge=b)
    yield make
    for b in bridges:
        b.close()


def send_of(state, track, bus):
    r = next(r for r in state["routes"] if r["name"] == track)
    return next(s for s in r["sends"] if s["bus"] == bus)


def with_send(ctx):
    run(ctx, "create_bus", name="Reverb", tracks=[])
    run(ctx, "add_send", tracks=["Chords"], bus_id="Reverb", level_db=-40)


# ---- through bridge_impl.lua ----

@requires_lua
@pytest.mark.parametrize("ardour", VERSIONS)
def test_send_curve_is_written_read_back_verified_and_undone_in_one_step(lua, ardour):
    b, ctx = lua(ardour)
    with_send(ctx)
    r = run(ctx, "write_automation", track_id="Chords", parameter="send",
            bus_id="Reverb", points=THROW)
    assert r["points_written"] == 4 and r["mode"] == "play" and r["bus_id"] == "Reverb"
    assert r["verified"]["changed"] is True
    assert any("send Reverb automation" in c for c in r["verified"]["changes"]), r["verified"]
    snd = send_of(b.state(), "Chords", "Reverb")
    assert len(snd["auto"]["points"]) == 4 and snd["auto"]["state"] == 4      # Play
    lane = run(ctx, "get_automation", track_id="Chords")["send Reverb"]
    assert lane["mode"] == "play" and lane["unit"] == "dB"
    assert [(round(p["beat"], 3), round(p["value"], 1)) for p in lane["points"]] == [
        (12, -40), (15, -40), (15.5, 0), (16, -40)]
    ov = run(ctx, "get_session_overview")
    chords = next(t for t in ov["tracks"] if t["track_id"] == "Chords")
    assert chords["sends"][0]["level_automation"] == "play"
    u = run(ctx, "undo")
    assert u["undone"] and u["restored"] is True
    snd = send_of(b.state(), "Chords", "Reverb")
    assert snd["auto"]["points"] == [] and snd["auto"]["state"] == 0
    assert round(20 * __import__("math").log10(snd["gain"]), 1) == -40      # level untouched


@requires_lua
@pytest.mark.parametrize("ardour", VERSIONS)
def test_send_curve_needs_a_send_and_refuses_above_plus_six(lua, ardour):
    b, ctx = lua(ardour)
    run(ctx, "create_bus", name="Reverb", tracks=[])
    err = fails(ctx, "write_automation", track_id="Chords", parameter="send",
                bus_id="Reverb", points=THROW)
    assert "has no send to Reverb" in err and "add_send" in err
    run(ctx, "add_send", tracks=["Chords"], bus_id="Reverb", level_db=-12)
    err = fails(ctx, "write_automation", track_id="Chords", parameter="send",
                bus_id="Reverb", points=[{"beat": 0, "value": 7}, {"beat": 4, "value": 0}])
    assert "+6 dB" in err
    assert "bus_id" in fails(ctx, "write_automation", track_id="Chords", parameter="send",
                             points=THROW)


@requires_lua
@pytest.mark.parametrize("ardour", VERSIONS)
def test_add_send_refuses_a_new_level_while_the_curve_plays(lua, ardour):
    b, ctx = lua(ardour)
    with_send(ctx)
    run(ctx, "write_automation", track_id="Chords", parameter="send", bus_id="Reverb",
        points=THROW)
    err = fails(ctx, "add_send", tracks=["Chords"], bus_id="Reverb", level_db=-6)
    assert "level curve playing" in err and "write_automation" in err
    # removing the curve gives the level back to add_send
    run(ctx, "write_automation", track_id="Chords", parameter="send", bus_id="Reverb",
        points=[], clear="all")
    r = run(ctx, "add_send", tracks=["Chords"], bus_id="Reverb", level_db=-6)
    assert r["sends"][0]["level_db"] == -6


@requires_lua
@pytest.mark.parametrize("ardour", VERSIONS)
def test_undoing_remove_send_brings_its_curve_back(lua, ardour):
    b, ctx = lua(ardour)
    with_send(ctx)
    run(ctx, "write_automation", track_id="Chords", parameter="send", bus_id="Reverb",
        points=THROW)
    run(ctx, "remove_send", tracks=["Chords"], bus_id="Reverb")
    u = run(ctx, "undo")
    assert u["undone"] and u["restored"] is True, u
    snd = send_of(b.state(), "Chords", "Reverb")
    assert len(snd["auto"]["points"]) == 4 and snd["auto"]["state"] == 4


@requires_lua
@pytest.mark.parametrize("ardour", VERSIONS)
def test_send_curve_keeps_its_beats_through_a_tempo_change(lua, ardour):
    b, ctx = lua(ardour)
    with_send(ctx)
    run(ctx, "write_automation", track_id="Chords", parameter="send", bus_id="Reverb",
        points=THROW)
    run(ctx, "set_tempo", bpm=90)
    lane = run(ctx, "get_automation", track_id="Chords")["send Reverb"]
    assert [round(p["beat"], 3) for p in lane["points"]] == [12, 15, 15.5, 16]


def test_send_pan_is_refused_with_the_reason():
    ctx = ToolContext(bridge=MockBridge())
    err = fails(ctx, "write_automation", track_id="x", parameter="send_pan",
                bus_id="Reverb", points=THROW)
    assert "follows the track's own pan" in err and "parameter='pan'" in err


# ---- through the Python mock ----

def mock_ctx():
    ctx = ToolContext(bridge=MockBridge())
    t = run(ctx, "create_midi_track", name="Keys")["track_id"]
    run(ctx, "create_bus", name="Reverb", tracks=[])
    run(ctx, "add_send", tracks=[t], bus_id="Reverb", level_db=-30)
    return ctx, t


def test_mock_send_curve_round_trip_and_undo():
    ctx, t = mock_ctx()
    r = run(ctx, "write_automation", track_id=t, parameter="send", bus_id="Reverb",
            points=THROW)
    assert r["verified"]["changed"] is True and r["bus_id"] == "Reverb"
    lane = run(ctx, "get_automation", track_id=t)["send Reverb"]
    assert lane["mode"] == "play" and len(lane["points"]) == 4
    err = fails(ctx, "add_send", tracks=[t], bus_id="Reverb", level_db=-6)
    assert "level curve playing" in err
    u = run(ctx, "undo")
    assert u["undone"] and u["restored"] is True
    assert run(ctx, "get_automation", track_id=t)["send Reverb"]["points"] == []


def test_mock_remove_send_takes_the_curve_and_undo_returns_it():
    ctx, t = mock_ctx()
    run(ctx, "write_automation", track_id=t, parameter="send", bus_id="Reverb", points=THROW)
    run(ctx, "remove_send", tracks=[t], bus_id="Reverb")
    assert "send Reverb" not in run(ctx, "get_automation", track_id=t)
    run(ctx, "undo")
    assert len(run(ctx, "get_automation", track_id=t)["send Reverb"]["points"]) == 4


def test_mock_send_curve_needs_a_send():
    ctx = ToolContext(bridge=MockBridge())
    t = run(ctx, "create_midi_track", name="Keys")["track_id"]
    run(ctx, "create_bus", name="Reverb", tracks=[])
    assert "add_send first" in fails(ctx, "write_automation", track_id=t, parameter="send",
                                     bus_id="Reverb", points=THROW)
