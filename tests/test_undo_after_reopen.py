"""Undo after Ardour quits and reopens while Stem stays up (2026-10-27).

The bridge's undo journal is a Lua global inside Ardour, so it is gone after
a restart, and its ids started again at stem-1. Stem (the agent daemon, the
web UI, a replay script) kept the old ids, so after a reopen:
- a new action got an id Stem already held, and "undo stem-1" undid the new
  one and then went on into the dead ones and reported failure;
- the verification used the fingerprint of the old stem-1;
- plain undo with nothing new done named a dead action.
"""
import pytest

from stem.agent.loop import ToolContext
from stem.tools import registry

from .luaharness import lua_ardour_bridge, requires_lua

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


def gain_db(b, name):
    import math
    return round(20 * math.log10(route(b.state(), name)["gain"]), 2)


@pytest.mark.parametrize("ardour", VERSIONS)
def test_action_ids_do_not_repeat_across_a_restart(session, ardour):
    b, ctx = session(ardour)
    first = run(ctx, "set_track_gain", track_id="Chords", gain_db=-6)["action_id"]
    b.restart_ardour()
    second = run(ctx, "set_track_gain", track_id="Chords", gain_db=-9)["action_id"]
    assert first != second


@pytest.mark.parametrize("ardour", VERSIONS)
def test_undo_after_reopen_takes_back_the_new_action_by_id_and_verifies_it(session, ardour):
    b, ctx = session(ardour)
    run(ctx, "set_track_gain", track_id="Chords", gain_db=-6)
    run(ctx, "set_track_gain", track_id="Chords", gain_db=-3)
    b.restart_ardour()
    new = run(ctx, "set_track_gain", track_id="Chords", gain_db=-12)["action_id"]
    assert gain_db(b, "Chords") == -12
    u = run(ctx, "undo", action_id=new)
    assert u["undone"] is True and u["restored"] is True, u
    assert gain_db(b, "Chords") == -3


@pytest.mark.parametrize("ardour", VERSIONS)
def test_plain_undo_after_reopen_undoes_the_new_action_then_says_the_old_ones_are_gone(session, ardour):
    b, ctx = session(ardour)
    run(ctx, "set_track_gain", track_id="Chords", gain_db=-6)
    b.restart_ardour()
    run(ctx, "create_bus", name="Reverb", tracks=[])
    run(ctx, "set_track_gain", track_id="Chords", gain_db=-12)
    u = run(ctx, "undo")
    assert u["undone"] and u["restored"] is True, u
    assert gain_db(b, "Chords") == -6
    u = run(ctx, "undo")
    assert u["undone"] and u["restored"] is True, u
    assert not any(r["name"] == "Reverb" for r in b.state()["routes"])
    u = run(ctx, "undo")                      # the -6 was made before the restart
    assert u["undone"] is False
    assert "reopen" in u["note"] or "restart" in u["note"], u
    assert gain_db(b, "Chords") == -6         # nothing touched
    from stem.tools.verification import journal_for
    assert all(e.action_id not in b._dead_ids for e in journal_for(b).entries)
    # and Stem's record is clean again: a new action undoes normally
    run(ctx, "set_track_gain", track_id="Chords", gain_db=-1)
    u = run(ctx, "undo")
    assert u["undone"] and u["restored"] is True, u
    assert gain_db(b, "Chords") == -6


@pytest.mark.parametrize("ardour", VERSIONS)
def test_undo_with_nothing_new_after_reopen_explains_and_does_not_block(session, ardour):
    b, ctx = session(ardour)
    run(ctx, "set_track_gain", track_id="Chords", gain_db=-6)
    run(ctx, "set_track_gain", track_id="Chords", gain_db=-3)
    b.restart_ardour()
    u = run(ctx, "undo")
    assert u["undone"] is False
    assert "reopen" in u["note"] or "restart" in u["note"], u
    assert b._action_seq == []                # the dead ids are dropped
    assert gain_db(b, "Chords") == -3
