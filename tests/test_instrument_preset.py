"""set_instrument_preset (2026-11-06): swap a loaded instrument's preset live,
on the mock bridge and through the real bridge_impl.lua under mock Ardour."""

import pytest

from stem import surge
from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge, match_preset_label
from stem.tools import registry
from stem.tools.plugins import preset_query

from .luaharness import lua_ardour_bridge, requires_lua

KIT = "http://drumkv1.sourceforge.net/lv2"


def surge_track(c, preset="Stem keys: DX EP"):
    tid, _ = c.bridge.create_midi_track("Keys", surge.SURGE_URI, preset)
    return tid


def test_preset_query_takes_the_patch_of_a_factory_path():
    assert preset_query("Keys/EP 1") == "EP 1"
    assert preset_query(" Stem keys: EP 1 ") == "Stem keys: EP 1"


def test_match_rules_exact_then_case_then_role_suffix_then_contained():
    labels = ["Stem keys: DX EP", "Stem keys: EP 1", "Stem bass: Sub 1", "Stem sub: Sub 1"]
    assert match_preset_label(labels, "Stem keys: EP 1") == "Stem keys: EP 1"
    assert match_preset_label(labels, "stem keys: dx ep") == "Stem keys: DX EP"
    # "EP 1" is the patch of one label; "DX EP" also contains "ep" but is not a suffix match
    assert match_preset_label(labels, "ep 1") == "Stem keys: EP 1"
    assert match_preset_label(labels, "sub 1") == "Stem bass: Sub 1"
    assert match_preset_label(labels, "Nope") is None


def test_swap_a_surge_patch_and_undo_it():
    c = ToolContext(bridge=MockBridge())
    t = surge_track(c)
    r = registry.execute("set_instrument_preset", {"track_id": t, "preset": "Keys/Soft Suitcase"}, c)
    assert r["preset"] == "Stem keys: Soft Suitcase" and r["previous"] == "Stem keys: DX EP"
    assert r["plugin_index"] == 0 and r["verified"]["changed"]
    assert any("[Stem keys: DX EP] -> " in c and "[Stem keys: Soft Suitcase]" in c for c in r["verified"]["changes"])
    assert c.bridge.tracks[t].plugins[0]["preset"] == "Stem keys: Soft Suitcase"
    assert registry.execute("undo", {"action_id": r["action_id"]}, c).get("undone")
    assert c.bridge.tracks[t].plugins[0]["preset"] == "Stem keys: DX EP"


def test_unknown_preset_lists_what_there_is_and_how_to_add_a_surge_patch():
    c = ToolContext(bridge=MockBridge())
    t = surge_track(c)
    r = registry.execute("set_instrument_preset", {"track_id": t, "preset": "Leads/Nonexistent"}, c)
    assert "no preset" in r["error"] and "Stem keys: EP 1" in r["error"]
    assert "--extra" in r["hint"]
    assert c.bridge.tracks[t].plugins[0]["preset"] == "Stem keys: DX EP"


def test_a_track_with_no_instrument_is_refused():
    c = ToolContext(bridge=MockBridge())
    tid, _ = c.bridge.create_midi_track("Empty")
    r = registry.execute("set_instrument_preset", {"track_id": tid, "preset": "Init"}, c)
    assert "no instrument" in r["error"]


def test_the_tool_is_documented():
    import pathlib
    doc = (pathlib.Path(__file__).resolve().parents[1] / "TOOLS.md").read_text()
    assert "`set_instrument_preset`" in doc


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_the_bridge_swaps_a_preset_live_and_undo_loads_the_old_one(tmp_path, ardour):
    b = lua_ardour_bridge(tmp_path, ardour=ardour, plugins=[KIT])
    try:
        c = ToolContext(bridge=b)
        tid, _ = b.create_midi_track("Kit", KIT, "Stem Deep House Kit")
        r = registry.execute("set_instrument_preset", {"track_id": tid, "preset": "french house kit"}, c)
        assert not r.get("error"), r
        assert r["preset"] == "Stem French House Kit" and r["previous"] == "Stem Deep House Kit"
        assert r["undoable"] is True
        assert registry.execute("undo", {"action_id": r["action_id"]}, c).get("undone")
        kit = next(p for t in b.get_session_overview().tracks if t.name == "Kit" for p in t.plugins)
        assert kit.get("preset") == "Stem Deep House Kit"
        bad = registry.execute("set_instrument_preset", {"track_id": tid, "preset": "Techno Kit"}, c)
        assert "no preset" in bad["error"] and "Stem Classic House Kit" in bad["error"]
    finally:
        b.close()
