"""Aux sends (add_send / remove_send and the send readback), end to end
through the real bridge_impl.lua over the Lua mock (2026-10-25).

Until today Stem neither reported nor made sends: a track sending to a
reverb bus looked like a track feeding only the Master. The mock's sends
follow what live 8.12 and 9.8 showed: Session:add_internal_sends puts an
InternalSend right after (or before) the Fader at -inf, makes no second
send to the same bus and none to the Master, and Route:nth_send lists
sends only.
"""
import pytest

from stem.agent.loop import ToolContext
from stem.tools import registry

from .luaharness import call, call_bridge, lua_ardour_bridge, requires_lua, run_script

pytestmark = requires_lua
VERSIONS = ["8", "9"]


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


def db(gain):
    import math
    return round(20 * math.log10(gain), 2)


@pytest.mark.parametrize("ardour", VERSIONS)
def test_add_send_makes_post_fader_sends_at_the_level_and_one_undo_removes_them(session, ardour):
    b, ctx = session(ardour)
    run(ctx, "create_bus", name="Reverb", tracks=[])
    r = run(ctx, "add_send", tracks=["Chords", "Drums"], bus_id="Reverb", level_db=-12)
    assert [(x["track_id"], x["level_db"], x["added"], x["placement"]) for x in r["sends"]] == [
        ("Chords", -12, True, "post"), ("Drums", -12, True, "post")]
    assert r["verified"]["changed"]
    assert "no effect on it yet" in r["hint"]
    s = b.state()
    for t in ("Chords", "Drums"):
        (snd,) = route(s, t)["sends"]
        assert snd["bus"] == "Reverb" and db(snd["gain"]) == -12 and snd["pre"] is False
        assert route(s, t)["feeds"] == ["Master"]          # the outputs stay put
    u = run(ctx, "undo")
    assert u["undone"] and u["restored"] is True
    s = b.state()
    assert route(s, "Chords")["sends"] == [] and route(s, "Drums")["sends"] == []
    assert route(s, "Reverb")["kind"] == "bus"               # only the sends went


@pytest.mark.parametrize("ardour", VERSIONS)
def test_sends_are_read_back_in_the_overview_and_get_buses(session, ardour):
    b, ctx = session(ardour)
    run(ctx, "create_bus", name="Reverb", tracks=[])
    run(ctx, "add_send", tracks=["Chords"], bus_id="Reverb", level_db=-9.5, pre_fader=True)
    ov = run(ctx, "get_session_overview")
    chords = next(t for t in ov["tracks"] if t["track_id"] == "Chords")
    assert chords["output"] == ["Master"]
    assert [(x["bus_id"], x["level_db"], x["placement"]) for x in chords["sends"]] == [
        ("Reverb", -9.5, "pre")]
    drums = next(t for t in ov["tracks"] if t["track_id"] == "Drums")
    assert "sends" not in drums
    (bus,) = ov["buses"]
    assert bus["bus_id"] == "Reverb" and bus["sent_from"] == [
        {"track_id": "Chords", "level_db": -9.5, "placement": "pre"}]
    buses = run(ctx, "get_buses")["buses"]
    assert buses[0]["sent_from"][0]["track_id"] == "Chords" and buses[0]["sends"] == []
    assert buses[0]["inputs"] == []                      # a send is not an output


@pytest.mark.parametrize("ardour", VERSIONS)
def test_add_send_again_sets_the_level_and_undo_puts_the_old_one_back(session, ardour):
    b, ctx = session(ardour)
    run(ctx, "create_bus", name="Reverb", tracks=[])
    run(ctx, "add_send", tracks=["Chords"], bus_id="Reverb", level_db=-12)
    r = run(ctx, "add_send", tracks=["Chords"], bus_id="Reverb", level_db=-6, pre_fader=True)
    (row,) = r["sends"]
    assert row["added"] is False and row["previous_level_db"] == -12 and row["level_db"] == -6
    assert "its place did not" in row["note"]
    (snd,) = route(b.state(), "Chords")["sends"]
    assert db(snd["gain"]) == -6 and snd["pre"] is False     # still one send, still post
    assert run(ctx, "undo")["restored"] is True
    (snd,) = route(b.state(), "Chords")["sends"]
    assert db(snd["gain"]) == -12


@pytest.mark.parametrize("ardour", VERSIONS)
def test_a_level_change_without_pre_fader_keeps_a_pre_fader_send_quietly(session, ardour):
    b, ctx = session(ardour)
    run(ctx, "create_bus", name="Reverb", tracks=[])
    run(ctx, "add_send", tracks=["Chords"], bus_id="Reverb", level_db=-12, pre_fader=True)
    (row,) = run(ctx, "add_send", tracks=["Chords"], bus_id="Reverb", level_db=-3)["sends"]
    assert row["placement"] == "pre" and "note" not in row and row["level_db"] == -3
    (snd,) = route(b.state(), "Chords")["sends"]
    assert snd["pre"] is True and db(snd["gain"]) == -3


@pytest.mark.parametrize("ardour", VERSIONS)
def test_remove_send_and_its_undo_puts_the_send_back_at_its_level_and_place(session, ardour):
    b, ctx = session(ardour)
    run(ctx, "create_bus", name="Delay", tracks=[])
    run(ctx, "add_send", tracks=["Chords"], bus_id="Delay", level_db=-15, pre_fader=True)
    r = run(ctx, "remove_send", tracks=["Chords"], bus_id="Delay")
    assert r["tracks"] == ["Chords"] and r["verified"]["changed"]
    assert route(b.state(), "Chords")["sends"] == []
    assert run(ctx, "undo")["restored"] is True
    (snd,) = route(b.state(), "Chords")["sends"]
    assert snd["bus"] == "Delay" and db(snd["gain"]) == -15 and snd["pre"] is True


def test_undoing_the_bus_takes_its_sends_with_it(session):
    b, ctx = session("9")
    run(ctx, "create_bus", name="Reverb", tracks=[])
    run(ctx, "add_send", tracks=["Chords"], bus_id="Reverb", level_db=-12)
    run(ctx, "undo")                     # the sends
    run(ctx, "undo")                     # the bus
    s = b.state()
    assert [x["name"] for x in s["routes"]] == ["Chords", "Drums"]
    assert route(s, "Chords")["sends"] == []


def test_add_send_refusals_change_nothing(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("create_bus", {"name": "Reverb", "tracks": []}),
        call("add_send", {"tracks": ["Chords"], "bus_id": "Drums", "level_db": -12}),
        call("add_send", {"tracks": ["Chords"], "bus_id": "Master", "level_db": -12}),
        call("add_send", {"tracks": ["Reverb"], "bus_id": "Reverb", "level_db": -12}),
        call("add_send", {"tracks": ["Chords"], "bus_id": "Nope", "level_db": -12}),
        call("add_send", {"tracks": ["Nope"], "bus_id": "Reverb", "level_db": -12}),
        call("add_send", {"tracks": ["Chords"], "bus_id": "Reverb", "level_db": 12}),
        call("remove_send", {"tracks": ["Chords"], "bus_id": "Reverb"}),
    ])
    assert "is a track, not a bus" in steps[1].error
    assert "Master is not a send target" in steps[2].error
    assert "cannot send to itself" in steps[3].error
    assert "no such bus" in steps[4].error
    assert "no such track" in steps[5].error
    assert "above +6 dB" in steps[6].error
    assert "has no send to Reverb" in steps[7].error
    assert all(r["sends"] == [] for r in steps[7].state["routes"])


def test_a_send_back_into_the_bus_feeding_it_is_refused(tmp_path):
    # Verb's output feeds Music; a send from Music into Verb would loop
    steps, _ = run_script(tmp_path, [
        call("create_bus", {"name": "Music", "tracks": []}),
        call("create_bus", {"name": "Verb", "tracks": []}),
        call("route_to_bus", {"tracks": ["Verb"], "bus_id": "Music"}),
        call("add_send", {"tracks": ["Music"], "bus_id": "Verb", "level_db": -12}),
    ])
    assert "Verb feeds Music" in steps[3].error


def test_a_send_ardour_does_not_make_is_reported_and_nothing_is_left(tmp_path):
    res = call_bridge(tmp_path, "add_send",
                      {"tracks": ["Chords", "Drums"], "bus_id": "Chords", "level_db": -12})
    assert res.error and "track, not a bus" in res.error
    steps, _ = run_script(tmp_path / "b", [
        call("create_bus", {"name": "Reverb", "tracks": []}),
        call("add_send", {"tracks": ["Chords"], "bus_id": "Reverb", "level_db": -12}),
    ], send_add_fails=True)
    assert "did not add a send from Chords" in steps[1].error
    assert route(steps[1].state, "Chords")["sends"] == []
