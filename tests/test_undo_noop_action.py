"""Undo of an action that changed nothing (2026-10-26 audit).

"Set the tempo to 120" at 120, or a fader to where it already is, verifies
as "nothing measurable changed" (true) but still takes an action id. Its
undo then changed nothing either, and was reported as restored: false with
"the action was probably never on the DAW's undo stack", the warning that
tells the agent to stop and alarm the user. The session is exactly as it was,
so that undo is restored.
"""
import pytest

from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.tools import registry

from .luaharness import lua_ardour_bridge, requires_lua


def _same_value_then_undo(ctx, tool, args):
    r = registry.execute(tool, args, ctx)
    assert r["verified"]["changed"] is False
    u = registry.execute("undo", {}, ctx)
    assert u["undone"] and u["restored"] is True and "warning" not in u, u
    assert "changed nothing" in u["note"]
    return u


@pytest.mark.parametrize("tool,args", [
    ("set_tempo", {"bpm": 120}),
    ("set_track_gain", {"track_id": "Chords", "gain_db": 0}),
])
@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_undo_of_a_same_value_set_is_restored(tmp_path, ardour, tool, args):
    b = lua_ardour_bridge(tmp_path / "s", ardour=ardour)
    try:
        _same_value_then_undo(ToolContext(bridge=b), tool, args)
    finally:
        b.close()


def test_undo_of_a_same_value_tempo_on_the_mock():
    _same_value_then_undo(ToolContext(bridge=MockBridge()), "set_tempo", {"bpm": 120})


def test_a_real_change_whose_undo_moves_nothing_is_still_caught(monkeypatch):
    ctx = ToolContext(bridge=MockBridge())
    registry.execute("set_tempo", {"bpm": 90}, ctx)
    monkeypatch.setattr(ctx.bridge, "undo", lambda action_id=None: True)
    u = registry.execute("undo", {}, ctx)
    assert u["restored"] is False and "never on the DAW's undo stack" in u["warning"]
