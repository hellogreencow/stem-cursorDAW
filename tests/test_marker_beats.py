"""add_marker by bar or beat on the mock (2026-10-23). Live, Ardour keeps
markers in audio time, so the bridge places a beat through the tempo map and
set_tempo moves markers back onto their beats (tests/test_tempo_map.py runs
the real bridge for that)."""
import pytest

from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.tools import registry


@pytest.fixture
def ctx():
    return ToolContext(bridge=MockBridge())


def run(ctx, tool, **args):
    r = registry.execute(tool, args, ctx)
    assert not (isinstance(r, dict) and r.get("error")), r
    return r



# ---- add_marker by bar or beat (2026-10-23) ----

def test_add_marker_by_bar_follows_the_meter_and_keeps_its_beat_on_tempo_change(ctx):
    run(ctx, "set_meter", meter="3/4")
    r = run(ctx, "add_marker", name="Chorus", bar=5)
    assert r["beat"] == 12
    run(ctx, "set_tempo", bpm=60)
    m = ctx.bridge.get_session_overview().markers[-1]
    assert m["beat"] == 12 and m["position"] == 12.0


def test_add_marker_takes_exactly_one_position(ctx):
    r = registry.execute("add_marker", {"name": "x", "bar": 2, "position_seconds": 1}, ctx)
    assert "exactly one" in r["error"]
    r = registry.execute("add_marker", {"name": "x"}, ctx)
    assert "exactly one" in r["error"]
    assert ctx.bridge.get_session_overview().markers == []
