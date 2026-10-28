"""save_session: save the Ardour session, or keep a named snapshot of it,
without touching undo (2026-10-28).

The bridge had a bare save_session handler but no tool, so the chat agent could
not save at all. The tool saves (or writes <name>.ardour beside the session
without switching to it), refuses names Ardour refuses (/ \\ : ;), refuses to
replace an existing snapshot unless asked, reports a save that wrote no file,
and leaves Stem's undo journal and Ardour's undo stack exactly as they were.
"""
import os

import pytest

from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.tools import registry

from .luaharness import call_bridge, lua_ardour_bridge, requires_lua

VERSIONS = ["8", "9"]


def run(ctx, tool, **args):
    r = registry.execute(tool, args, ctx)
    assert not (isinstance(r, dict) and r.get("error")), r
    return r


# ---------- the tool over the Python mock ----------

def test_save_session_is_registered_as_not_mutating_and_documented():
    t = registry.get("save_session")
    assert t is not None and t.mutates is False
    from pathlib import Path
    doc = (Path(__file__).resolve().parents[1] / "TOOLS.md").read_text()
    assert "`save_session`" in doc


def test_plain_save_over_the_mock():
    ctx = ToolContext(bridge=MockBridge())
    r = run(ctx, "save_session")
    assert r["saved"] is True and r["snapshot"] == "mock-session"
    assert r.get("is_snapshot") is not True
    assert "unchanged" in r["undo_history"]
    assert "verified" not in r and "warning" not in r


def test_snapshot_strips_ardour_suffix_and_refuses_to_replace_unless_asked():
    ctx = ToolContext(bridge=MockBridge())
    r = run(ctx, "save_session", snapshot="before drop.ardour")
    assert r["snapshot"] == "before drop" and r["is_snapshot"] is True
    assert "still working on" in r["note"]
    again = registry.execute("save_session", {"snapshot": "before drop"}, ctx)
    assert "already exists" in again["error"]
    r = run(ctx, "save_session", snapshot="before drop", overwrite=True)
    assert r["replaced"] is True


@pytest.mark.parametrize("name", ["a/b", "a\\b", "v1:2", "x;y"])
def test_illegal_snapshot_names_are_refused_before_ardour(name):
    b = MockBridge()
    r = registry.execute("save_session", {"snapshot": name}, ToolContext(bridge=b))
    assert "cannot contain" in r["error"]
    assert not getattr(b, "saved_snapshots", {})


@pytest.mark.parametrize("name", ["   ", ".hidden"])
def test_empty_or_hidden_snapshot_names_are_refused(name):
    r = registry.execute("save_session", {"snapshot": name}, ToolContext(bridge=MockBridge()))
    assert "error" in r


def test_undo_after_a_save_still_undoes_the_action_before_it_over_the_mock():
    b = MockBridge()
    ctx = ToolContext(bridge=b)
    run(ctx, "set_tempo", bpm=124)
    run(ctx, "save_session", snapshot="at 124")
    u = run(ctx, "undo")
    assert u["undone"] is True
    assert b.get_session_overview().tempo == 120


# ---------- end to end through the real bridge_impl.lua ----------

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


@requires_lua
@pytest.mark.parametrize("ardour", VERSIONS)
def test_plain_save_writes_the_current_snapshot_without_switching(session, ardour):
    b, ctx = session(ardour)
    r = run(ctx, "save_session")
    assert r["saved"] and r["snapshot"] == "MockSession" and r["is_snapshot"] is False
    assert r["file"].endswith("/session/MockSession.ardour") and os.path.getsize(r["file"]) > 0
    calls = b.ardour_calls()
    assert "save_state MockSession" in calls
    assert not any(c.startswith("BEGIN:") for c in calls)   # no reversible command


@requires_lua
@pytest.mark.parametrize("ardour", VERSIONS)
def test_snapshot_is_written_beside_and_an_existing_one_needs_overwrite(session, ardour):
    b, ctx = session(ardour)
    r = run(ctx, "save_session", snapshot="before drop")
    assert r["is_snapshot"] is True and r["current_snapshot"] == "MockSession"
    assert r["file"].endswith("/session/before drop.ardour") and os.path.exists(r["file"])
    assert "save_state before drop" in b.ardour_calls()          # not "... switch"
    refused = registry.execute("save_session", {"snapshot": "before drop"}, ctx)
    assert "already exists" in refused["error"] and "overwrite" in refused["error"]
    r = run(ctx, "save_session", snapshot="before drop", overwrite=True)
    assert r["replaced"] is True
    # naming the current snapshot is a plain save
    r = run(ctx, "save_session", snapshot="MockSession")
    assert r["is_snapshot"] is False


@requires_lua
@pytest.mark.parametrize("ardour", VERSIONS)
def test_undo_after_save_takes_back_the_action_before_it_and_the_journal_is_untouched(session, ardour):
    b, ctx = session(ardour)
    run(ctx, "set_tempo", bpm=124)
    before = b._call("get_undo_journal")
    run(ctx, "save_session", snapshot="at 124")
    after = b._call("get_undo_journal")
    assert after["count"] == before["count"] == 1
    u = run(ctx, "undo")
    assert u["undone"] is True and u["restored"] is True, u
    assert run(ctx, "get_session_overview")["tempo"] == 120


@requires_lua
def test_the_bridge_itself_refuses_illegal_names(tmp_path):
    res = call_bridge(tmp_path, "save_session", {"snapshot": "a:b"})
    assert res.result["ok"] is False and "cannot contain ':'" in res.result["error"]
    assert not any(c.startswith("save_state") for c in res.calls)


@requires_lua
@pytest.mark.parametrize("profile,words", [
    ({"save_fails": True}, "save_state returned -1"),
    ({"save_no_file": True}, "missing or empty"),
])
def test_a_failed_save_is_reported_not_claimed(session, profile, words):
    b, ctx = session("9", **profile)
    r = registry.execute("save_session", {}, ctx)
    assert words in r["error"]
