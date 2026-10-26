"""make_tracks_audible is one undo (2026-10-26).

bridge_impl.lua has journaled fix_silent_instruments' inverse (remove the
synth it added, or put back the one it replaced) when asked with
journal=true, but ArdourBridge never asked: the tool reported "not undoable"
and its undo reason pointed at Ardour's own undo, which keeps no record of
plugin changes. Found by the Oct 26 audit of every mutating tool through the
real bridge (changed? one undo restores?).
"""
import pytest

from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.tools import registry

from .luaharness import lua_ardour_bridge, requires_lua


@pytest.fixture
def lua(tmp_path):
    bridges = []

    def make(ardour="9"):
        b = lua_ardour_bridge(tmp_path / f"s{len(bridges)}", ardour=ardour, effects=True)
        bridges.append(b)
        return b, ToolContext(bridge=b)
    yield make
    for b in bridges:
        b.close()


def instruments(ctx):
    ov = registry.execute("get_session_overview", {}, ctx)
    return {t["track_id"]: t.get("instrument") for t in ov["tracks"]}


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_make_tracks_audible_undoes_in_one_step(lua, ardour):
    b, ctx = lua(ardour)
    before = instruments(ctx)
    r = registry.execute("make_tracks_audible", {}, ctx)
    assert r["count"] >= 1 and r["verified"]["changed"] is True
    assert r["undo"]["available"] is True and "warning" not in r and "undo_note" not in r
    u = registry.execute("undo", {}, ctx)
    assert u["undone"] and u["restored"] is True, u
    assert instruments(ctx) == before


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_make_tracks_audible_with_nothing_to_fix_is_a_clean_noop(lua, ardour):
    b, ctx = lua(ardour)
    registry.execute("make_tracks_audible", {}, ctx)
    r = registry.execute("make_tracks_audible", {}, ctx)
    assert r["count"] == 0 and r["noop"] is True and "warning" not in r
    assert r["undo"] == {"available": False, "reason": r["undo"]["reason"]}
    assert "nothing to change" in r["undo"]["reason"]
    # the earlier fix is still the one undo takes back
    u = registry.execute("undo", {}, ctx)
    assert u["undone"] and u["restored"] is True


def test_bridge_without_support_is_not_called_a_noop():
    r = registry.execute("make_tracks_audible", {}, ToolContext(bridge=MockBridge()))
    assert not r.get("noop") and "not supported" in r.get("note", "")
