"""Automation curves: write_automation / get_automation.

Stem could set one fixed fader value, and since the live run it refuses
even that while a fader lane plays automation. A beat needs movement over
time — a pad fading in over the intro, hats swept left to right, a part
dropped out for a bar — so these tools write Ardour's own gain and pan
lanes, by session beat, as one undoable action each.

Three layers are tested:
  * bridge_impl.lua under the Lua mock of Ardour (tests/lua/mock_ardour.lua),
    whose AutomationList model follows what real 8.12 / 9.8 did
    (LIVE_ARDOUR.md, "Automation curves");
  * MockBridge and the tool registry (validation, verification, undo);
  * ArdourBridge's request shape and its undo bookkeeping when the bridge
    refuses an undo.
"""
import pytest

from stem.agent.loop import ToolContext
from stem.bridge.ardour import ArdourBridge
from stem.bridge.base import GAIN_SILENCE_DB, check_automation_points
from stem.bridge.mock import MockBridge
from stem.tools import registry
from stem.tools.verification import diff, fingerprint

from .luaharness import call, requires_lua, run_script, user

BEAT = 24000          # samples per beat at the mock's 120 bpm / 48 kHz


def pts(*pairs):
    return [{"beat": b, "value": v} for b, v in pairs]


def lane(step, track, parameter="gain"):
    r = step.track(track)[f"{parameter}_auto"]
    return r["state"], [(p["s"], round(p["v"], 6)) for p in r["points"]]


def clean(step):
    h = step.state["history"]
    return h["open"] == "" and h["warnings"] == []


# ----------------------------------------------------------------------
# bridge_impl.lua under the Lua mock
# ----------------------------------------------------------------------

@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_fade_in_writes_the_lane_by_session_beat_and_plays_it(tmp_path, ardour):
    steps, calls = run_script(tmp_path, [
        call("write_automation", {"track_id": "Chords", "parameter": "gain",
                                  "points": pts((0, -90), (16, 0))}),
        call("get_automation", {"track_id": "Chords"}),
    ], ardour=ardour)
    w, g = steps
    assert w.error is None, w.response
    assert w.result["points_written"] == 2 and w.result["undoable"] is True
    assert w.result["mode"] == "play" and w.result["previous_mode"] == "manual"
    state, points = lane(w, "Chords")
    assert state == 4                                  # ARDOUR.AutoState.Play
    assert points == [(0, 0.0), (16 * BEAT, 1.0)]      # -90 dB -> silence
    got = g.result["gain"]
    assert got["mode"] == "play"
    assert [(p["beat"], round(p["value"], 6)) for p in got["points"]] == \
        [(0, GAIN_SILENCE_DB), (16, 0.0)]
    assert g.result["pan"]["points"] == []
    assert clean(w)
    # one named command on Ardour's own stack, so its Ctrl-Z sees it too
    assert w.state["history"]["undo"][-1] == "Stem: gain automation on Chords"


@requires_lua
def test_range_replaces_only_the_stretch_it_covers(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("write_automation", {"track_id": "Chords", "parameter": "gain",
                                  "points": pts((0, -90), (16, 0), (32, 0))}),
        call("write_automation", {"track_id": "Chords", "parameter": "gain",
                                  "points": pts((8, -6), (12, -6))}),
    ])
    assert steps[1].error is None, steps[1].response
    assert steps[1].result["points_removed"] == 0
    _, points = lane(steps[1], "Chords")
    assert [s for s, _ in points] == [0, 8 * BEAT, 12 * BEAT, 16 * BEAT, 32 * BEAT]
    assert points[1][1] == pytest.approx(0.501187, rel=1e-4)


@requires_lua
def test_range_drops_old_points_inside_it_and_none_merges(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("write_automation", {"track_id": "Chords", "parameter": "gain",
                                  "points": pts((0, 0), (4, -6), (8, 0), (12, -6))}),
        call("write_automation", {"track_id": "Chords", "parameter": "gain",
                                  "points": pts((2, -3), (9, -3))}),
        call("write_automation", {"track_id": "Chords", "parameter": "gain",
                                  "points": pts((20, 0)), "clear": "none"}),
    ])
    assert steps[1].result["points_removed"] == 2       # beats 4 and 8
    _, after_range = lane(steps[1], "Chords")
    assert [s // BEAT for s, _ in after_range] == [0, 2, 9, 12]
    _, merged = lane(steps[2], "Chords")
    assert [s // BEAT for s, _ in merged] == [0, 2, 9, 12, 20]


@requires_lua
def test_pan_maps_minus_one_to_hard_left_azimuth_zero(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("write_automation", {"track_id": "Drums", "parameter": "pan",
                                  "points": pts((0, -1), (4, 0), (8, 1))}),
        call("get_automation", {"track_id": "Drums"}),
    ])
    assert steps[0].error is None, steps[0].response
    state, points = lane(steps[0], "Drums", "pan")
    assert state == 4
    assert points == [(0, 0.0), (4 * BEAT, 0.5), (8 * BEAT, 1.0)]
    back = steps[1].result["pan"]["points"]
    assert [(p["beat"], p["value"]) for p in back] == [(0, -1), (4, 0), (8, 1)]


@requires_lua
def test_beats_convert_through_the_tempo_map(tmp_path):
    """At 90 BPM a beat is 32000 samples, not the 24000 of 120 BPM."""
    steps, _ = run_script(tmp_path, [
        call("write_automation", {"track_id": "Chords", "parameter": "gain",
                                  "points": pts((16, 0), (32, -90))}),
    ], bpm=90)
    _, points = lane(steps[0], "Chords")
    assert [s for s, _ in points] == [512000, 1024000]


@requires_lua
def test_undo_restores_points_and_mode_exactly(tmp_path):
    steps, _ = run_script(tmp_path, [
        user("set_gain_automation", track="Chords", state="Off"),
        user("draw_automation", track="Chords", parameter="gain", samples=4 * BEAT, value=0.5),
        call("ping"),
        call("write_automation", {"track_id": "Chords", "parameter": "gain",
                                  "points": pts((0, -90), (16, 0))}),
        call("undo"),
    ])
    before, wrote, undone = steps[2], steps[3], steps[4]
    assert lane(wrote, "Chords") != lane(before, "Chords")
    assert undone.result["undone"] is True, undone.response
    assert lane(undone, "Chords") == lane(before, "Chords")
    assert undone.state["journal_depth"] == before.state["journal_depth"]
    assert undone.state["history"]["undo"][-1] == "Stem: undo gain automation on Chords"
    assert clean(undone)


@requires_lua
def test_undo_refuses_after_the_user_drew_on_the_lane(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("write_automation", {"track_id": "Drums", "parameter": "pan",
                                  "points": pts((0, -1), (16, 1))}),
        user("draw_automation", track="Drums", parameter="pan", samples=4 * BEAT, value=0.9),
        call("undo"),
    ])
    wrote, refused = steps[0], steps[2]
    assert refused.result["undone"] is False
    assert refused.result["dropped"] is True
    assert "edited since Stem wrote it" in refused.result["error"]
    _, points = lane(refused, "Drums", "pan")
    assert (4 * BEAT, 0.9) in points                    # the user's point stays


@requires_lua
def test_ardours_own_undo_of_a_stem_write_then_stem_undo_refuses(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("ping"),
        call("write_automation", {"track_id": "Chords", "parameter": "gain",
                                  "points": pts((0, -90), (8, 0))}),
        user("ctrl_z"),
        call("undo"),
    ])
    base, ctrlz, refused = steps[0], steps[2], steps[3]
    assert lane(ctrlz, "Chords")[1] == lane(base, "Chords")[1]
    assert refused.result["undone"] is False
    assert lane(refused, "Chords")[1] == lane(base, "Chords")[1]


@requires_lua
def test_removing_the_curve_hands_the_fader_back(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("write_automation", {"track_id": "Chords", "parameter": "gain",
                                  "points": pts((0, -90), (16, 0))}),
        call("set_track_gain", {"track_id": "Chords", "gain_db": -3.0}),
        call("write_automation", {"track_id": "Chords", "parameter": "gain",
                                  "points": [], "clear": "all"}),
        call("set_track_gain", {"track_id": "Chords", "gain_db": -3.0}),
    ])
    assert "change the curve with write_automation" in steps[1].error
    removed = steps[2]
    assert removed.error is None, removed.response
    assert removed.result["mode"] == "manual"
    assert removed.result["points_removed"] == 2
    assert lane(removed, "Chords") == (0, [])
    assert steps[3].error is None, steps[3].response


@requires_lua
@pytest.mark.parametrize("args, words", [
    ({"parameter": "volume", "points": pts((0, 0))}, "gain, pan, send or plugin"),
    ({"parameter": "gain", "points": pts((0, 12))}, "+6 dB"),
    ({"parameter": "pan", "points": pts((0, 1.5))}, "-1 (left) to 1 (right)"),
    ({"parameter": "gain", "points": pts((4, 0), (4, -6))}, "two points on beat 4"),
    ({"parameter": "gain", "points": []}, "no points to write"),
    ({"parameter": "gain", "points": pts((-1, 0))}, "beat >= 0"),
    ({"parameter": "gain", "points": pts((0, 0)), "clear": "some"}, "clear must be"),
])
def test_bad_requests_raise_and_journal_nothing(tmp_path, args, words):
    steps, calls = run_script(tmp_path, [
        call("ping"),
        call("write_automation", {"track_id": "Chords", **args}),
    ])
    before, failed = steps
    assert failed.error and words in failed.error, failed.response
    assert failed.state["journal_depth"] == before.state["journal_depth"]
    assert lane(failed, "Chords") == lane(before, "Chords")
    assert not any("alist" in c for c in calls), calls
    assert clean(failed)


@requires_lua
def test_unknown_track_is_an_error(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("write_automation", {"track_id": "Nope", "parameter": "gain",
                                  "points": pts((0, 0))}),
        call("get_automation", {"track_id": "Nope"}),
    ])
    assert "no such track" in steps[0].error
    assert "no such track" in steps[1].error


@requires_lua
def test_a_rewrite_failing_half_way_puts_the_lane_back(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("write_automation", {"track_id": "Chords", "parameter": "gain",
                                  "points": pts((0, 0), (4, -6))}),
        call("write_automation", {"track_id": "Chords", "parameter": "gain",
                                  "points": pts((8, 0), (12, -6), (16, 0)),
                                  "clear": "none"}),
    ], add_fails_after=3)
    ok, failed = steps
    assert failed.error and "add failed" in failed.error
    assert lane(failed, "Chords") == lane(ok, "Chords")
    assert failed.state["journal_depth"] == ok.state["journal_depth"]
    assert clean(failed)


@requires_lua
def test_refuses_while_another_command_is_open(tmp_path):
    steps, _ = run_script(tmp_path, [
        user("open_dangling_command"),
        call("write_automation", {"track_id": "Chords", "parameter": "gain",
                                  "points": pts((0, 0))}),
    ])
    assert "unfinished edit open" in steps[1].error
    assert lane(steps[1], "Chords") == (0, [])


# ----------------------------------------------------------------------
# MockBridge + tools
# ----------------------------------------------------------------------

def mock_with_pad():
    bridge = MockBridge()
    ctx = ToolContext(bridge=bridge)
    track = registry.execute("create_midi_track", {"name": "Pad"}, ctx)["track_id"]
    return bridge, ctx, track


def test_tool_fade_in_is_verified_and_undoable():
    bridge, ctx, pad = mock_with_pad()
    r = registry.execute("write_automation", {
        "track_id": pad, "parameter": "gain",
        "points": pts((0, -90), (16, 0))}, ctx)
    assert "error" not in r, r
    assert r["verified"]["changed"] is True
    assert any("gain automation 0 -> 2 points" in c for c in r["verified"]["changes"])
    assert r["undo"]["available"] is True
    got = registry.execute("get_automation", {"track_id": pad}, ctx)
    assert got["gain"]["mode"] == "play"
    assert [(p["beat"], p["value"]) for p in got["gain"]["points"]] == [(0, -90), (16, 0)]
    u = registry.execute("undo", {"action_id": r["action_id"]}, ctx)
    assert u["undone"] is True and u["restored"] is True, u
    assert registry.execute("get_automation", {"track_id": pad}, ctx)["gain"] == {
        "mode": "manual", "unit": "dB", "points": []}


def test_set_track_gain_is_refused_while_the_lane_plays_then_works_again():
    bridge, ctx, pad = mock_with_pad()
    registry.execute("write_automation", {"track_id": pad, "parameter": "gain",
                                          "points": pts((0, -90), (16, 0))}, ctx)
    refused = registry.execute("set_track_gain", {"track_id": pad, "gain_db": -3}, ctx)
    assert "write_automation" in refused["error"]
    registry.execute("write_automation", {"track_id": pad, "parameter": "gain",
                                          "points": [], "clear": "all"}, ctx)
    ok = registry.execute("set_track_gain", {"track_id": pad, "gain_db": -3}, ctx)
    assert "error" not in ok, ok


def test_play_false_leaves_the_mode_alone():
    bridge, ctx, pad = mock_with_pad()
    r = registry.execute("write_automation", {"track_id": pad, "parameter": "pan",
                                              "points": pts((0, -1), (8, 1)),
                                              "play": False}, ctx)
    assert r["mode"] == "manual"


@pytest.mark.parametrize("raw, words", [
    ({"parameter": "volume", "points": pts((0, 0))}, "invalid input"),
    ({"parameter": "gain", "points": pts((0, 7))}, "+6 dB"),
    ({"parameter": "pan", "points": pts((0, -2))}, "-1 (left)"),
    ({"parameter": "gain", "points": pts((1, 0), (1, -3))}, "two points on beat 1"),
    ({"parameter": "gain", "points": []}, "no points to write"),
])
def test_tool_refuses_bad_curves_without_touching_the_session(raw, words):
    bridge, ctx, pad = mock_with_pad()
    depth = len(bridge._undo_stack)
    r = registry.execute("write_automation", {"track_id": pad, **raw}, ctx)
    assert words in r["error"], r
    assert len(bridge._undo_stack) == depth
    assert bridge.automation == {}


def test_check_points_clamps_gain_floor_and_sorts():
    assert check_automation_points("gain", pts((8, -200), (0, 0)), "range") == \
        [(0.0, 0.0), (8.0, GAIN_SILENCE_DB)]


def test_fingerprint_sees_a_written_curve():
    bridge, ctx, pad = mock_with_pad()
    before = fingerprint(bridge, [pad])
    bridge.write_automation(pad, "pan", pts((0, -1), (4, 1)))
    after = fingerprint(bridge, [pad])
    d = diff(before, after)
    assert d["changed"] is True
    assert f"{pad}: pan automation 0 -> 2 points, mode manual -> play" in d["details"]


def test_agent_prompt_points_at_write_automation():
    from stem.agent.loop import SYSTEM
    assert "write_automation" in SYSTEM


# ----------------------------------------------------------------------
# ArdourBridge
# ----------------------------------------------------------------------

class FakeArdour(ArdourBridge):
    def __init__(self, responses):
        self._action_seq = []
        self.sent = []
        self._responses = responses

    def _call(self, method, args=None):
        self.sent.append((method, args))
        r = self._responses.get(method)
        return r(args) if callable(r) else (r or {})


def test_ardour_bridge_sends_sorted_validated_points_and_records_the_id():
    b = FakeArdour({"write_automation": {"ok": True, "action_id": "stem-7",
                                         "points_written": 2}})
    out = b.write_automation("Pad", "gain", pts((16, 0), (0, -120)))
    method, args = b.sent[0]
    assert method == "write_automation"
    assert args["points"] == [{"beat": 0.0, "value": GAIN_SILENCE_DB},
                              {"beat": 16.0, "value": 0.0}]
    assert args["clear"] == "range" and args["play"] is True
    assert out["action_id"] == "stem-7" and b._action_seq == ["stem-7"]


def test_ardour_bridge_rejects_a_bad_curve_before_calling_ardour():
    b = FakeArdour({})
    with pytest.raises(ValueError):
        b.write_automation("Pad", "pan", pts((0, 3)))
    assert b.sent == [] and b._action_seq == []


def test_a_refused_and_dropped_undo_does_not_wedge_the_next_one():
    """Live 9.8: Stem wrote A then B, the user drew on B's lane, undo was
    refused. The bridge drops B's entry while refusing; before this fix the
    Python side kept B's id on top, so every later undo named an id the
    bridge no longer had and was refused forever."""
    journal = ["stem-1", "stem-2"]

    def undo(args):
        top = journal[-1]
        if args.get("action_id") not in (None, top):
            return {"ok": False, "undone": False, "error": "not the most recent"}
        journal.pop()
        if top == "stem-2":
            return {"ok": False, "undone": False, "dropped": True,
                    "error": "cannot undo 'gain automation on Pad': the lane has been edited"}
        return {"ok": True, "undone": True}

    b = FakeArdour({"undo": undo})
    b._action_seq = ["stem-1", "stem-2"]
    b._bridge_ids = {"stem-1", "stem-2"}
    assert b.undo() is False
    assert "lane has been edited" in b.last_undo_error
    assert b._action_seq == ["stem-1"]
    assert b.undo() is True
    assert b._action_seq == []


def test_undo_tool_passes_the_bridges_reason_on():
    class Refusing(MockBridge):
        last_undo_error = "cannot undo 'x': the lane has been edited since Stem wrote it"

        def undo(self, action_id=None):
            return False
    ctx = ToolContext(bridge=Refusing())
    r = registry.execute("undo", {}, ctx)
    assert r["undone"] is False
    assert "lane has been edited" in r["note"]
