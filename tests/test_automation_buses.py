"""Automation on buses, and where a removed curve leaves the control.

Both came out of the 2026-10-06 live run (LIVE_ARDOUR.md, "Pan direction
and automation on audio tracks and buses"):
  * a bus is not in the overview's track list, so its lanes were never read
    by verification: a fade written on a bus (it played: the exported mix
    faded) verified as "nothing measurable changed", and its undo said
    restored: false although the lane came back;
  * removing a curve leaves the control where the curve had it at the
    playhead (after a -1 -> +1 pan sweep, with the playhead at 0, hard left).
"""
import pytest

from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.tools import registry
from stem.tools.verification import fingerprint

from .luaharness import call, requires_lua, run_script, user


def pts(*pairs):
    return [{"beat": b, "value": v} for b, v in pairs]


class BusBridge(MockBridge):
    """A MockBridge whose overview, like the live one, lists tracks only:
    the route "Bus" exists (its lanes read and write) but is not a track."""
    def get_session_overview(self):
        ov = super().get_session_overview()
        ov.tracks = [t for t in ov.tracks if t.name != "Bus"]
        return ov


def _bus_ctx():
    ctx = ToolContext(bridge=BusBridge())
    bus = registry.execute("create_midi_track", {"name": "Bus"}, ctx)["track_id"]
    assert all(t.track_id != bus for t in ctx.bridge.get_session_overview().tracks)
    return ctx, bus


def test_a_curve_written_on_a_bus_verifies_as_changed():
    ctx, bus = _bus_ctx()
    r = registry.execute("write_automation", {"track_id": bus, "parameter": "gain",
                                              "points": pts((0, 0), (8, -40))}, ctx)
    assert "error" not in r, r
    assert r["verified"]["changed"] is True, r["verified"]
    assert any("gain automation 0 -> 2 points" in c for c in r["verified"]["changes"])


def test_undoing_a_bus_curve_reports_restored():
    ctx, bus = _bus_ctx()
    r = registry.execute("write_automation", {"track_id": bus, "parameter": "pan",
                                              "points": pts((0, -1), (8, -1))}, ctx)
    u = registry.execute("undo", {"action_id": r["action_id"]}, ctx)
    assert u.get("restored") is True, u
    assert ctx.bridge.get_automation(bus)["pan"]["points"] == []


def test_an_unknown_id_in_scope_is_still_skipped_quietly():
    ctx, _ = _bus_ctx()
    fp = fingerprint(ctx.bridge, ["no-such-route"])
    assert fp["partial"] is False and "no-such-route" not in fp.get("automation", {})


def test_removing_a_curve_says_where_the_control_stays():
    ctx = ToolContext(bridge=MockBridge())
    tid = registry.execute("create_midi_track", {"name": "Hats"}, ctx)["track_id"]
    registry.execute("write_automation", {"track_id": tid, "parameter": "pan",
                                          "points": pts((0, -1), (8, 1))}, ctx)
    r = registry.execute("write_automation", {"track_id": tid, "parameter": "pan",
                                              "points": [], "clear": "all"}, ctx)
    assert r["mode"] == "manual"
    assert r["value_now"] == -1            # playhead at 0: where the sweep starts
    assert "100% left" in r["value_note"]
    # a write that adds points carries no such note
    w = registry.execute("write_automation", {"track_id": tid, "parameter": "pan",
                                              "points": pts((0, 0), (4, 0))}, ctx)
    assert "value_note" not in w


def test_removing_a_gain_curve_mid_song_keeps_the_level_at_the_playhead():
    ctx = ToolContext(bridge=MockBridge())
    tid = registry.execute("create_midi_track", {"name": "Pad"}, ctx)["track_id"]
    registry.execute("write_automation", {"track_id": tid, "parameter": "gain",
                                          "points": pts((0, -40), (8, 0))}, ctx)
    ctx.bridge.locate(2.0)                 # beat 4 at 120 bpm
    r = registry.execute("write_automation", {"track_id": tid, "parameter": "gain",
                                              "points": [], "clear": "all"}, ctx)
    assert r["value_now"] == pytest.approx(-20.0)
    assert "-20.0 dB" in r["value_note"]


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_bridge_reports_value_now_only_when_a_curve_is_removed(tmp_path, ardour):
    steps, _ = run_script(tmp_path, [
        call("write_automation", {"track_id": "Chords", "parameter": "pan",
                                  "points": pts((0, -1), (8, 1))}),
        call("write_automation", {"track_id": "Chords", "parameter": "pan",
                                  "points": [], "clear": "all"}),
    ], ardour=ardour)
    w, rm = steps
    assert w.error is None and rm.error is None, (w.response, rm.response)
    assert "value_now" not in w.result
    assert isinstance(rm.result["value_now"], (int, float))
    assert -1.0 <= rm.result["value_now"] <= 1.0


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_undo_puts_back_the_value_the_curve_drove(tmp_path, ardour):
    """Pan hard left, play it (the control follows the curve to azimuth 0),
    undo: the lane is empty and Manual again, and the pan is centred again
    instead of staying hard left."""
    steps, calls = run_script(tmp_path, [
        call("write_automation", {"track_id": "Chords", "parameter": "pan",
                                  "points": pts((0, -1), (8, -1))}),
        user("playback_drives", track="Chords", parameter="pan", value=0.0),
        call("undo"),
    ], ardour=ardour)
    w, _, u = steps
    assert w.error is None and u.error is None, (w.response, u.response)
    pan = u.track("Chords")["pan_auto"]
    assert pan["points"] == [] and pan["state"] == 0
    assert u.track("Chords")["pan"] == pytest.approx(0.5)


@requires_lua
def test_undo_leaves_the_value_to_a_lane_that_was_already_playing(tmp_path):
    steps, calls = run_script(tmp_path, [
        user("set_gain_automation", track="Chords", state="Play"),
        call("write_automation", {"track_id": "Chords", "parameter": "gain",
                                  "points": pts((0, -90), (8, 0))}),
        user("playback_drives", track="Chords", parameter="gain", value=0.5),
        call("undo"),
    ])
    assert steps[-1].error is None, steps[-1].response
    # the lane plays again after the undo, so the curve drives the value;
    # Stem does not set it (a set under Play is ignored by Ardour anyway)
    assert steps[-1].track("Chords")["gain_auto"]["state"] != 0
    assert "gain set" not in calls and "gain set IGNORED (automation Play)" not in calls
