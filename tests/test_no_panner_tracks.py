"""Tracks without a panner, and stereo audio tracks (live 2026-10-09).

A track whose output is one channel (1-in/1-out) has no panner: in real 8.12
and 9.8 pan_azimuth_control() is a null pointer. Live, Stem already handled
it: get_automation reports the pan lane as "none" with a reason and still
reads gain; write_automation on pan refuses with the reason; gain curves
work. These tests keep it that way, and keep a pan-less route from breaking
the reads that walk every route (set_tempo's curve snapshot).

Stereo audio tracks (a 2-in/2-out panner) were measured from exports on both
versions and behave like the mono ones: -1 is hard left, +1 hard right, a
-1 -> +1 sweep is symmetric. Nothing in the bridge depends on the channel
count, so there is nothing more to model.
"""
from .luaharness import call, requires_lua, run_script, user

import pytest


def pts(*pairs):
    return [{"beat": b, "value": v} for b, v in pairs]


MONO = [user("add_audio_track", name="Mono", panner=False)]


def route(step, name):
    return next(r for r in step.state["routes"] if r["name"] == name)


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_get_automation_reports_no_pan_lane_and_still_reads_gain(tmp_path, ardour):
    steps, _ = run_script(tmp_path, MONO + [
        call("get_automation", {"track_id": "Mono"}),
    ], ardour=ardour)
    got = steps[-1]
    assert got.error is None, got.response
    assert got.result["pan"]["mode"] == "none"
    assert "not panned" in got.result["pan"]["note"]
    assert got.result["gain"]["mode"] == "manual"


@requires_lua
def test_a_pan_curve_on_a_track_without_a_panner_is_refused_and_leaves_nothing(tmp_path):
    steps, _ = run_script(tmp_path, MONO + [
        call("write_automation", {"track_id": "Mono", "parameter": "pan",
                                  "points": pts((0, -1), (8, 1)), "clear": "all"}),
    ])
    w = steps[-1]
    assert w.error and "not panned" in w.error, w.response
    assert w.state["history"]["undo"] == []
    assert w.state["journal_depth"] == 0


@requires_lua
def test_gain_curves_work_on_a_track_without_a_panner(tmp_path):
    steps, _ = run_script(tmp_path, MONO + [
        call("write_automation", {"track_id": "Mono", "parameter": "gain",
                                  "points": pts((0, -20), (4, 0)), "clear": "all"}),
        call("undo"),
    ])
    w, u = steps[-2], steps[-1]
    assert w.error is None, w.response
    assert len(route(w, "Mono")["gain_auto"]["points"]) == 2
    assert u.error is None and u.result["undone"] is True, u.response
    assert route(u, "Mono")["gain_auto"]["points"] == []


@requires_lua
def test_set_tempo_with_a_pan_less_track_in_the_session(tmp_path):
    """set_tempo snapshots every route's gain and pan lanes to keep curves
    on their beats; a route with no pan lane must not stop it."""
    steps, _ = run_script(tmp_path, MONO + [
        call("write_automation", {"track_id": "Mono", "parameter": "gain",
                                  "points": pts((0, -20), (4, 0)), "clear": "all"}),
        call("set_tempo", {"bpm": 90}),
        call("get_automation", {"track_id": "Mono"}),
    ], lanes_follow_tempo=False)
    t, got = steps[-2], steps[-1]
    assert t.error is None, t.response
    assert [p["beat"] for p in got.result["gain"]["points"]] == [0, 4]
