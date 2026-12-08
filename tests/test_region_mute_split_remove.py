"""Mute, remove or split a single region.

LIVE (2026-10-17, LIVE_ARDOUR.md "Song sections"): there was no tool to take
a part out of a section, so the 2-bar drop in the song run (keys and bass out
for bars 13-14) had to be faked with -90 dB gain curves on whole tracks.
"Do a drop", "no bass in the chorus" are ordinary asks. set_region_muted,
remove_region and split_region are each one undoable step; undo of a remove
or a split puts the same region back (same id, same layer).

Real bridge_impl.lua under tests/lua/mock_ardour.lua (120 bpm, 48 kHz: one
beat = 24000 samples; region "pos" in ticks), and the Python MockBridge.
"""
import pytest

from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.tools.core import registry

from .luaharness import call, requires_lua, run_script

TPB = 1920
BEAT = 24000


def note(pitch, start, length=0.5, velocity=100):
    return {"pitch": pitch, "start_beat": start, "length_beats": length,
            "velocity": velocity, "channel": 0}


EIGHT = [note(60 + (i % 5), float(i)) for i in range(8)]          # 2 bars, beats 0-8
SIXTEEN = [note(48 + (i % 7), float(i)) for i in range(16)]       # 4 bars, beats 0-16


def regions_of(step, track="Chords"):
    return sorted((r["pos"], r["length_ticks"], r["muted"]) for r in step.track(track)["regions"])


def clean(step):
    h = step.state["history"]
    return h["open"] == "" and h["warnings"] == []


def same_routes(a, b):
    """Route state with each track's regions in timeline order (a region put
    back is appended to the playlist's list, which Ardour keeps unordered)."""
    def norm(step):
        out = []
        for r in step.state["routes"]:
            r = dict(r)
            r["regions"] = sorted(r["regions"], key=lambda g: (g["pos"], g["layer"]))
            out.append(r)
        return out
    return norm(a) == norm(b)


def heard(step):
    return sorted(n["start_beat"] for n in step.result["notes"])


# ---------------- the bridge (real Lua) ----------------

@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_mute_one_region_silences_it_and_one_undo_brings_it_back(tmp_path, ardour):
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": EIGHT}),
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 1}),
        call("list_regions", {"track_id": "Chords"}),
    ], ardour=ardour)
    copy_id = steps[1].result["copy_region_ids"][0]
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": EIGHT}),
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 1}),
        call("set_region_muted", {"track_id": "Chords", "region_index": 1, "muted": True}),
        call("get_midi_notes", {"track_id": "Chords"}),
        call("get_regions", {"track_id": "Chords"}),
        call("set_region_muted", {"track_id": "Chords", "region_index": 1, "muted": True}),
        call("undo"),
        call("undo"),
        call("get_midi_notes", {"track_id": "Chords"}),
    ], ardour=ardour)
    dup, mute, notes, regs, again, undo_noop, undo_mute, notes_after = steps[1:]
    assert mute.error is None, mute.response
    assert mute.result["muted"] is True and mute.result["changed"] is True
    assert mute.result["undoable"] is True
    assert (mute.result["from_beat"], mute.result["to_beat"]) == (8, 16)
    assert regions_of(mute) == [(0, 8 * TPB, False), (8 * TPB, 8 * TPB, True)]
    assert clean(mute)
    # the copy's notes no longer play, and the reads say so
    assert heard(notes) == list(range(8))
    copy = regs.result["regions"][1]
    assert copy["muted"] is True and copy["hidden_notes"] == 8
    # muting again changes nothing, but is still one (empty) action
    assert again.error is None and again.result["changed"] is False
    assert undo_noop.error is None and undo_mute.error is None
    assert regions_of(undo_mute) == [(0, 8 * TPB, False), (8 * TPB, 8 * TPB, False)]
    assert same_routes(undo_mute, dup)
    assert heard(notes_after) == list(range(16))
    assert clean(undo_mute)


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_a_note_into_a_muted_region_is_refused_and_says_how_to_unmute(tmp_path, ardour):
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": EIGHT}),
        call("set_region_muted", {"track_id": "Chords", "region_index": 0}),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(72, 2.0)]}),
        call("set_region_muted", {"track_id": "Chords", "region_index": 0, "muted": False}),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(72, 2.0)]}),
    ], ardour=ardour)
    assert steps[1].error is None, steps[1].response
    assert "muted region" in steps[2].error and "set_region_muted" in steps[2].error
    assert steps[3].error is None and steps[3].result["muted"] is False
    assert steps[4].error is None, steps[4].response


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_remove_region_and_undo_puts_the_same_region_back(tmp_path, ardour):
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": EIGHT}),
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 2}),
        call("get_regions", {"track_id": "Chords"}),
        call("remove_region", {"track_id": "Chords", "region_index": 1}),
        call("get_midi_notes", {"track_id": "Chords"}),
        call("undo"),
        call("get_regions", {"track_id": "Chords"}),
    ], ardour=ardour)
    dup, before, rm, notes, undo, after = steps[1:]
    middle = before.result["regions"][1]["region_id"]
    assert rm.error is None, rm.response
    assert rm.result["region_id"] == middle
    assert (rm.result["from_beat"], rm.result["to_beat"]) == (8, 16)
    assert rm.result["notes_removed"] == 8 and rm.result["regions_left"] == 2
    assert regions_of(rm) == [(0, 8 * TPB, False), (16 * TPB, 8 * TPB, False)]
    assert heard(notes) == list(range(8)) + list(range(16, 24))
    assert clean(rm)
    assert undo.error is None, undo.response
    assert [g["region_id"] for g in after.result["regions"]] == \
        [g["region_id"] for g in before.result["regions"]]
    assert same_routes(undo, dup)
    assert clean(undo)


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_undo_of_a_remove_puts_a_buried_region_back_under_the_one_on_top(tmp_path, ardour):
    # a copy laid over the original (at_beat 0) is on top; removing the
    # original underneath and undoing must not put it back on top, or the
    # notes the copy covered would play again
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": EIGHT}),
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 1,
                                  "at_beat": 0}),
        call("get_regions", {"track_id": "Chords"}),
        call("ping"),
    ], ardour=ardour)
    regs = steps[2].result["regions"]
    bottom = next(g for g in regs if g["layer"] == 0)["region_id"]
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": EIGHT}),
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 1,
                                  "at_beat": 0}),
        call("remove_region", {"track_id": "Chords", "region_id": bottom}),
        call("undo"),
        call("get_regions", {"track_id": "Chords"}),
    ], ardour=ardour)
    dup, rm, undo, after = steps[1:]
    assert rm.error is None, rm.response
    assert undo.error is None, undo.response
    back = next(g for g in after.result["regions"] if g["region_id"] == bottom)
    assert back["layer"] == 0
    assert sorted(g["layer"] for g in undo.track("Chords")["regions"]) == [0, 1]
    assert same_routes(undo, dup)


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_split_then_mute_the_middle_is_a_two_bar_drop_inside_a_four_bar_loop(tmp_path, ardour):
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": SIXTEEN}),
        call("split_region", {"track_id": "Chords", "region_index": 0, "at_beat": 8}),
        call("split_region", {"track_id": "Chords", "region_index": 1, "at_beat": 12}),
        call("set_region_muted", {"track_id": "Chords", "region_index": 1}),
        call("get_midi_notes", {"track_id": "Chords"}),
        call("undo"), call("undo"), call("undo"),
    ], ardour=ardour)
    made, s1, s2, mute, notes, u1, u2, u3 = steps
    assert s1.error is None, s1.response
    assert len(s1.result["new_region_ids"]) == 2
    assert [(p["from_beat"], p["to_beat"]) for p in s1.result["pieces"]] == [(0, 8), (8, 16)]
    assert regions_of(s1) == [(0, 8 * TPB, False), (8 * TPB, 8 * TPB, False)]
    assert s2.error is None, s2.response
    assert regions_of(mute) == [(0, 8 * TPB, False), (8 * TPB, 4 * TPB, True),
                                (12 * TPB, 4 * TPB, False)]
    assert heard(notes) == [0, 1, 2, 3, 4, 5, 6, 7, 12, 13, 14, 15]
    for s in (s1, s2, mute, u1, u2, u3):
        assert s.error is None, s.response
        assert clean(s)
    assert same_routes(u3, made)


@requires_lua
@pytest.mark.parametrize("at", [0, 8, 9.5])
def test_split_outside_or_on_the_edge_of_the_region_is_refused(tmp_path, at):
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": EIGHT}),
        call("split_region", {"track_id": "Chords", "region_index": 0, "at_beat": at}),
    ])
    assert steps[1].error and "not inside that region" in steps[1].error
    assert regions_of(steps[1]) == regions_of(steps[0])
    assert steps[1].state["journal_depth"] == steps[0].state["journal_depth"]


@requires_lua
def test_a_copy_of_a_muted_region_is_muted_too(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": EIGHT}),
        call("set_region_muted", {"track_id": "Chords", "region_index": 0}),
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 1}),
    ])
    assert steps[2].error is None, steps[2].response
    assert regions_of(steps[2]) == [(0, 8 * TPB, True), (8 * TPB, 8 * TPB, True)]


# ---------------- tools on the Python mock ----------------

def _ctx(notes=SIXTEEN):
    b = MockBridge()
    tid, _ = b.create_midi_track("Keys")
    ctx = ToolContext(bridge=b)
    r = registry.execute("insert_midi_notes", {"track_id": tid, "notes": notes}, ctx)
    assert not r.get("error"), r
    return tid, ctx


def _regs(tid, ctx):
    return [(g["position_beat"], g["length_beats"], g["muted"])
            for g in registry.execute("list_regions", {"track_id": tid}, ctx)["regions"]]


def _heard(tid, ctx):
    return sorted(n["start_beat"] for n in
                  registry.execute("get_midi_notes", {"track_id": tid}, ctx)["notes"])


def test_mock_mute_says_which_bars_went_silent_and_verifies():
    tid, ctx = _ctx(EIGHT)
    dup = registry.execute("duplicate_region", {"track_id": tid, "region_index": 0, "times": 1}, ctx)
    r = registry.execute("set_region_muted", {"track_id": tid,
                                              "region_id": dup["copy_region_ids"][0]}, ctx)
    assert not r.get("error"), r
    assert r["muted"] is True and r["changed"] is True
    assert r["span_note"] == "silent from beat 8 to 16 (bars 3-4)"
    assert any("muted or unmuted" in d for d in r["verified"]["changes"]), r["verified"]
    assert _regs(tid, ctx) == [(0, 8, False), (8, 8, True)]
    assert _heard(tid, ctx) == list(range(8))
    assert registry.execute("undo", {}, ctx).get("error") is None
    assert _regs(tid, ctx) == [(0, 8, False), (8, 8, False)]
    assert _heard(tid, ctx) == list(range(16))


def test_mock_insert_into_a_muted_region_is_refused():
    tid, ctx = _ctx(EIGHT)
    registry.execute("set_region_muted", {"track_id": tid, "region_index": 0}, ctx)
    r = registry.execute("insert_midi_notes", {"track_id": tid, "notes": [note(72, 3.0)]}, ctx)
    assert "muted region" in r["error"] and "set_region_muted" in r["error"]
    registry.execute("set_region_muted", {"track_id": tid, "region_index": 0, "muted": False}, ctx)
    assert _heard(tid, ctx) == list(range(8))


def test_mock_remove_and_undo_keep_the_region_id():
    tid, ctx = _ctx(EIGHT)
    dup = registry.execute("duplicate_region", {"track_id": tid, "region_index": 0, "times": 2}, ctx)
    mid = dup["copy_region_ids"][0]
    r = registry.execute("remove_region", {"track_id": tid, "region_id": mid}, ctx)
    assert not r.get("error"), r
    assert r["notes_removed"] == 8 and r["regions_left"] == 2
    assert _regs(tid, ctx) == [(0, 8, False), (16, 8, False)]
    registry.execute("undo", {}, ctx)
    ids = [g["region_id"] for g in registry.execute("list_regions", {"track_id": tid}, ctx)["regions"]]
    assert ids[1] == mid and len(ids) == 3


def test_mock_removing_every_region_then_writing_gets_a_new_id():
    tid, ctx = _ctx(EIGHT)
    first = registry.execute("list_regions", {"track_id": tid}, ctx)["regions"][0]["region_id"]
    registry.execute("remove_region", {"track_id": tid, "region_index": 0}, ctx)
    assert _heard(tid, ctx) == []
    registry.execute("insert_midi_notes", {"track_id": tid, "notes": EIGHT}, ctx)
    again = registry.execute("list_regions", {"track_id": tid}, ctx)["regions"][0]["region_id"]
    assert again != first


def test_mock_split_and_mute_the_middle_for_a_drop():
    tid, ctx = _ctx()
    s1 = registry.execute("split_region", {"track_id": tid, "region_index": 0, "at_beat": 8}, ctx)
    right = s1["new_region_ids"][1]
    s2 = registry.execute("split_region", {"track_id": tid, "region_id": right, "at_beat": 12}, ctx)
    m = registry.execute("set_region_muted", {"track_id": tid,
                                              "region_id": s2["new_region_ids"][0]}, ctx)
    assert not m.get("error"), m
    assert _regs(tid, ctx) == [(0, 8, False), (8, 4, True), (12, 4, False)]
    assert _heard(tid, ctx) == [0, 1, 2, 3, 4, 5, 6, 7, 12, 13, 14, 15]
    for _ in range(3):
        registry.execute("undo", {}, ctx)
    assert _regs(tid, ctx) == [(0, 16, False)]
    assert _heard(tid, ctx) == list(range(16))


def test_mock_split_outside_the_region_is_an_error_and_records_nothing():
    tid, ctx = _ctx(EIGHT)
    depth = len(ctx.bridge._undo_stack)
    r = registry.execute("split_region", {"track_id": tid, "region_index": 0, "at_beat": 8}, ctx)
    assert "not inside that region" in r["error"]
    assert len(ctx.bridge._undo_stack) == depth


def test_mock_copy_of_a_muted_region_is_muted_and_unmutes_with_its_notes():
    tid, ctx = _ctx(EIGHT)
    registry.execute("set_region_muted", {"track_id": tid, "region_index": 0}, ctx)
    dup = registry.execute("duplicate_region", {"track_id": tid, "region_index": 0, "times": 1}, ctx)
    assert _regs(tid, ctx) == [(0, 8, True), (8, 8, True)]
    registry.execute("set_region_muted", {"track_id": tid, "region_id": dup["copy_region_ids"][0],
                                          "muted": False}, ctx)
    assert _heard(tid, ctx) == list(range(8, 16))


def test_the_agent_is_told_to_mute_regions_for_a_drop_not_fake_it_with_gain():
    from stem.agent.loop import SYSTEM
    assert "set_region_muted" in SYSTEM and "split_region" in SYSTEM
    assert "drop a part out" not in SYSTEM
