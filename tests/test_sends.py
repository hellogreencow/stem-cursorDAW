"""Aux sends on the Python side (2026-10-25): the MockBridge's add_send /
remove_send mirror bridge_impl.lua, the tools verify a send as a change,
and the ArdourBridge reads sends without claiming "none" from a bridge that
does not report them."""
import pytest

from stem.agent.loop import ToolContext
from stem.bridge.ardour import ArdourBridge
from stem.bridge.mock import MockBridge
from stem.tools import registry


def run(ctx, tool, **args):
    return registry.execute(tool, args, ctx)


@pytest.fixture
def ctx():
    b = MockBridge()
    c = ToolContext(bridge=b)
    c.ids = {}
    for name in ("Keys", "Lead"):
        c.ids[name] = run(c, "create_midi_track", name=name)["track_id"]
    assert not run(c, "create_bus", name="Reverb", tracks=[]).get("error")
    return c


def ids(ctx, *names):
    return [ctx.ids[n] for n in names]


def test_add_send_reports_verifies_and_undoes(ctx):
    r = run(ctx, "add_send", tracks=ids(ctx, "Keys", "Lead"), bus_id="Reverb", level_db=-14)
    assert not r.get("error"), r
    assert [s["track_id"] for s in r["sends"]] == ids(ctx, "Keys", "Lead")
    assert all(s["added"] and s["placement"] == "post" for s in r["sends"])
    assert r["verified"]["changed"]
    ov = run(ctx, "get_session_overview")
    keys = next(t for t in ov["tracks"] if t["name"] == "Keys")
    assert keys["sends"] == [{"bus_id": "Reverb", "level_db": -14.0, "active": True,
                              "placement": "post"}]
    (bus,) = ov["buses"]
    assert [x["track_id"] for x in bus["sent_from"]] == ids(ctx, "Keys", "Lead")
    u = run(ctx, "undo")
    assert u["undone"] and u["restored"] is True
    ov = run(ctx, "get_session_overview")
    assert all("sends" not in t for t in ov["tracks"])


def test_level_change_on_an_existing_send(ctx):
    run(ctx, "add_send", tracks=ids(ctx, "Keys"), bus_id="Reverb", level_db=-14)
    r = run(ctx, "add_send", tracks=ids(ctx, "Keys"), bus_id="Reverb", level_db=-8)
    (row,) = r["sends"]
    assert row["added"] is False and row["previous_level_db"] == -14 and row["level_db"] == -8
    assert "hint" not in r                     # no new send, no bus advice
    assert r["verified"]["changed"]
    assert any("sends Reverb -14 dB post -> Reverb -8 dB post" in c
               for c in r["verified"]["changes"]), r["verified"]


def test_remove_send_and_refusals(ctx):
    run(ctx, "add_send", tracks=ids(ctx, "Keys"), bus_id="Reverb", level_db=-14)
    assert run(ctx, "remove_send", tracks=ids(ctx, "Keys"), bus_id="Reverb")["tracks"] == ids(ctx, "Keys")
    assert "has no send" in run(ctx, "remove_send", tracks=ids(ctx, "Keys"), bus_id="Reverb")["error"]
    assert "not a bus" in run(ctx, "add_send", tracks=ids(ctx, "Keys"), bus_id=ctx.ids["Lead"])["error"]
    assert "Master is not a send target" in run(ctx, "add_send", tracks=ids(ctx, "Keys"),
                                                 bus_id="Master")["error"]
    assert "cannot send to itself" in run(ctx, "add_send", tracks=["Reverb"],
                                          bus_id="Reverb")["error"]
    assert run(ctx, "add_send", tracks=ids(ctx, "Keys"), bus_id="Reverb", level_db=9).get("error")


def test_hint_when_the_bus_has_no_effect_and_none_once_it_has(ctx):
    r = run(ctx, "add_send", tracks=ids(ctx, "Keys"), bus_id="Reverb", level_db=-14)
    assert "add_effect a reverb" in r["hint"]
    ctx.bridge.buses["Reverb"].plugins.append({"name": "Dragonfly Room Reverb"})
    r = run(ctx, "add_send", tracks=ids(ctx, "Lead"), bus_id="Reverb", level_db=-14)
    assert "hint" not in r


class _Fake(ArdourBridge):
    def __init__(self, reply):
        self.reply = reply
        self._action_seq = []

    def _call(self, method, args=None):
        return self.reply


def _track(**extra):
    return {"track_id": "Keys", "name": "Keys", "kind": "midi", **extra}


def test_ardour_bridge_reads_sends_and_tells_unreported_from_none():
    base = {"name": "s", "tempo": 120, "markers": {}}
    old = _Fake({**base, "tracks": [_track()], "buses": [{"bus_id": "Reverb", "name": "Reverb"}]})
    ov = old.get_session_overview()
    assert ov.tracks[0].sends is None and "sent_from" not in ov.buses[0]
    new = _Fake({**base,
                 "tracks": [_track(sends={}),
                            {**_track(), "track_id": "Lead", "name": "Lead",
                             "sends": [{"bus_id": "Reverb", "silent": True,
                                        "placement": "pre", "active": True}]}],
                 "buses": [{"bus_id": "Reverb", "name": "Reverb", "sends": {},
                            "sent_from": [{"track_id": "Lead", "placement": "pre"}]}]})
    ov = new.get_session_overview()
    assert ov.tracks[0].sends == []                     # empty Lua table
    assert ov.tracks[1].sends == [{"bus_id": "Reverb", "level_db": None,
                                   "placement": "pre", "active": True}]  # -inf
    assert ov.buses[0]["sends"] == []
    assert ov.buses[0]["sent_from"] == [{"track_id": "Lead", "placement": "pre",
                                         "level_db": None}]


def test_deep_house_guide_shares_one_reverb_through_sends():
    from stem.bridge.mock import MockBridge
    r = registry.execute("get_style_guide", {"style": "deep house"},
                         ToolContext(bridge=MockBridge()))
    mix = " ".join(r["mix"]) if isinstance(r.get("mix"), list) else str(r)
    assert "create_bus 'Reverb'" in mix and "add_send keys" in mix
    assert "kick and bass get no send" in mix
