"""create_saw_stack through the real bridge over the Lua mock (2026-10-27).

The Oct 26 audit ran every mutating tool through bridge_impl.lua over the Lua
mock (does it report a change, does one undo restore?) except
create_saw_stack: the mock had no MDA JX10. It has one now, with the 24
parameters, ranges and defaults of Debian's mda-lv2 JX10.ttl.
"""
import pytest

from stem.agent.loop import ToolContext
from stem.tools import registry
from stem.tools.mixing import JX10, SAW_STACK_BASE

from .luaharness import lua_ardour_bridge, requires_lua

pytestmark = requires_lua


@pytest.fixture
def session(tmp_path):
    bridges = []

    def make(ardour="9"):
        b = lua_ardour_bridge(tmp_path / f"s{len(bridges)}", ardour=ardour, effects=True,
                              plugins=[JX10, "https://community.ardour.org/node/7596"])
        bridges.append(b)
        return b, ToolContext(bridge=b)
    yield make
    for b in bridges:
        b.close()


def params(ctx, track):
    r = registry.execute("get_plugins", {"track_id": track, "plugin": 0}, ctx)
    plug = r["plugins"][0]
    return plug, {p["name"]: p["value"] for p in plug.get("parameters", [])}


@pytest.mark.parametrize("ardour", ["8", "9"])
def test_saw_stack_reports_its_change_and_one_undo_restores(session, ardour):
    b, ctx = session(ardour)
    before = registry.execute("get_session_overview", {}, ctx)
    r = registry.execute("create_saw_stack", {"name": "Chords Wide"}, ctx)
    assert not r.get("error"), r
    assert r["verified"]["changed"] is True, r
    names = {t["track_id"] for t in registry.execute("get_session_overview", {}, ctx)["tracks"]}
    assert {"Chords Wide L", "Chords Wide R"} <= names
    for side, fine, sign in (("L", 0.56, -1), ("R", 0.63, 1)):
        plug, vals = params(ctx, f"Chords Wide {side}")
        assert plug["name"] == "MDA JX10"
        assert vals["OSC Fine"] == pytest.approx(fine)
        assert vals["Tuning"] == pytest.approx(0.5 + sign * 0.02)
        for k, v in SAW_STACK_BASE.items():
            assert vals[k] == pytest.approx(v), k
    buses = registry.execute("get_buses", {}, ctx)
    assert any(x["bus_id"] == "Chords Wide" for x in buses["buses"])
    u = registry.execute("undo", {}, ctx)
    assert u["undone"] and u["restored"] is True, u
    after = registry.execute("get_session_overview", {}, ctx)
    assert [t["track_id"] for t in after["tracks"]] == [t["track_id"] for t in before["tracks"]]
    assert not (after.get("buses") or [])


@pytest.mark.parametrize("ardour", ["8", "9"])
def test_jx10_in_the_mock_reports_debians_defaults(session, ardour):
    b, ctx = session(ardour)
    registry.execute("create_midi_track", {"name": "Lead", "instrument_id": JX10}, ctx)
    plug, vals = params(ctx, "Lead")
    assert len(vals) == 24
    assert vals["VCF Freq"] == pytest.approx(0.9) and vals["OSC Tune"] == pytest.approx(0.37)


@pytest.mark.parametrize("ardour", ["8", "9"])
def test_a_synth_setting_is_seen_as_a_change_and_its_undo_is_checked(session, ardour):
    # get_automation's plugin values skipped instruments, so a synth tweak
    # (and create_saw_stack's 13 JX10 settings) verified as "nothing
    # measurable changed" and its undo could not be confirmed
    b, ctx = session(ardour)
    registry.execute("create_midi_track", {"name": "Lead", "instrument_id": JX10}, ctx)
    r = registry.execute("set_plugin_parameter", {"track_id": "Lead", "plugin": 0,
                                                  "parameter": "VCF Freq", "value": 0.4}, ctx)
    assert r["verified"]["changed"] is True, r
    assert any("VCF Freq" in c for c in r["verified"]["changes"])
    u = registry.execute("undo", {}, ctx)
    assert u["undone"] and u["restored"] is True, u
    assert params(ctx, "Lead")[1]["VCF Freq"] == pytest.approx(0.9)
