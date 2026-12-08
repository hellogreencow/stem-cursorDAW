"""create_saw_stack (2026-10-24): two detuned JX10 copies panned apart on a bus.

The Python mock's instruments carry no parameter list, so the JX10 settings
are recorded by a stub here; the real parameter names and the measurement
come from the live 8.12 run (LIVE_ARDOUR.md "Wide saw stack")."""
from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.tools import registry
from stem.tools.mixing import JX10, SAW_STACK_BASE


def run(ctx, tool, **a):
    r = registry.execute(tool, a, ctx)
    assert not (isinstance(r, dict) and r.get("error")), r
    return r


def bridge():
    b = MockBridge()
    b.calls = []

    def spy(tid, idx, name, value):
        b.calls.append((tid, idx, name, value))
        return {"action_id": b._checkpoint(), "parameter": name, "value": value}
    b.set_plugin_parameter = spy
    return b


def names(b):
    return {t.track_id: t.name for t in b.get_session_overview().tracks}


def test_saw_stack_makes_two_panned_detuned_copies_on_a_bus():
    b = bridge()
    ctx = ToolContext(bridge=b)
    r = run(ctx, "create_saw_stack", name="Chords")
    nm = names(b)
    assert [nm[t] for t in r["track_ids"]] == ["Chords L", "Chords R"]
    for t in r["track_ids"]:
        assert b.tracks[t].plugins[0]["id"] == JX10
    set_on = {(nm[t], n) for t, i, n, v in b.calls}
    for side in ("Chords L", "Chords R"):
        for n in list(SAW_STACK_BASE) + ["OSC Fine", "Tuning"]:
            assert (side, n) in set_on
    assert all(i == 0 for _, i, _, _ in b.calls)
    pans = [b.automation[t]["pan"]["points"][0][1] for t in r["track_ids"]]
    assert pans == [-0.85, 0.85]
    buses = run(ctx, "get_buses")["buses"]
    bus = next(x for x in buses if x["bus_id"] == r["bus_id"])
    assert sorted(bus["inputs"]) == sorted(r["track_ids"]) or \
        sorted(bus["inputs"]) == ["Chords L", "Chords R"]
    assert r["action_id"] == r["action_ids"][0] and len(r["action_ids"]) == 2 * (1 + 14 + 1) + 1


def test_saw_stack_detune_sets_opposite_tunings_and_width():
    b = bridge()
    r = run(ToolContext(bridge=b), "create_saw_stack", name="S", detune_cents=6, width=0.5)
    nm = names(b)
    tun = {nm[t]: v for t, _, n, v in b.calls if n == "Tuning"}
    assert tun == {"S L": 0.47, "S R": 0.53}
    fine = {nm[t]: v for t, _, n, v in b.calls if n == "OSC Fine"}
    assert fine["S L"] != fine["S R"]
    assert [b.automation[t]["pan"]["points"][0][1] for t in r["track_ids"]] == [-0.5, 0.5]


def test_saw_stack_undo_takes_it_all_back():
    b = bridge()
    ctx = ToolContext(bridge=b)
    before = sorted(names(b).values())
    run(ctx, "create_saw_stack", name="W")
    assert "W L" in names(b).values()
    u = run(ctx, "undo")
    assert u["undone"]
    assert sorted(names(b).values()) == before
