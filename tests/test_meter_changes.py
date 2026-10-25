"""Meter changes later in the song (2026-10-25).

Stem writes one meter, at the start, and counts every bar in it. A meter
change a user makes in Ardour later in the song is now read back (the tempo
map has no list of meter points in Lua, so the bridge reads meter_at every
half beat, and bbt_at for the bar) and get_session_overview warns that bar
numbers from there on are off. The mock follows live 8.12/9.8: meter_at at
the exact beat of a change still reads the old meter.
"""
import pytest

from stem.agent.loop import ToolContext
from stem.tools import registry

from .luaharness import call, lua_ardour_bridge, requires_lua, run_script, user

pytestmark = requires_lua


def test_meter_changes_are_read_back_with_the_bar_they_open(tmp_path):
    steps, _ = run_script(tmp_path, [
        user("add_meter_change", beat=16, divisions=3, note_value=4),
        user("add_meter_change", beat=25, divisions=6, note_value=8),
        call("get_session_overview", {}),
    ])
    assert steps[-1].result["meter_changes"] == [
        {"bar": 5, "beat": 16, "meter": "3/4"}, {"bar": 8, "beat": 25, "meter": "6/8"}]


def test_one_meter_reads_no_changes(tmp_path):
    steps, _ = run_script(tmp_path, [call("get_session_overview", {})])
    assert steps[-1].result["meter_changes"] in ([], {})


@pytest.mark.parametrize("ardour", ["8", "9"])
def test_overview_tool_warns_that_bars_after_a_change_are_off(tmp_path, ardour):
    plain = lua_ardour_bridge(tmp_path / "plain", ardour=ardour)
    b = lua_ardour_bridge(tmp_path / "changed", ardour=ardour, meter_changes="16:3/4")
    try:
        ov = registry.execute("get_session_overview", {}, ToolContext(bridge=plain))
        assert "meter_changes" not in ov and "meter_warning" not in ov
        ov = registry.execute("get_session_overview", {}, ToolContext(bridge=b))
        assert ov["meter_changes"] == [{"bar": 5, "beat": 16, "meter": "3/4"}]
        assert "at bar 5 (beat 16)" in ov["meter_warning"] and "by beat" in ov["meter_warning"]
        assert ov["beats_per_bar"] == 4.0
    finally:
        b.close()
        plain.close()
