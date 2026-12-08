"""Editing one half of a split region, and growing a region over notes it hides.

LIVE (2026-10-19, LIVE_ARDOUR.md "Editing after a split"): Ardour's split
gives two regions that read ONE MIDI source, each showing its own part of it.
Edits inside either half stayed in that half on stock 8.12 and 9.8. What
leaked was a region GROWING over source it did not show:
- "end on keys": split a 2-bar region at beat 4, remove the second half, add
  one hit at beat 5. The first half grew to beat 8 and the 4 deleted notes
  came back with it ("notes 4 -> 9" for one note inserted).
- move the second half to beat 12, add a note at beat 5: the first half grew
  over the moved half's notes, so they played twice (beats 4-7 and 12-15),
  and the new note, written into the shared source, played at 5 and at 13.
- a copy of a split half carries the whole source, so growing the copy later
  brings back the other half's notes too.
Now a region only grows over source that holds no notes and that no other
region shows; past that point the new notes get a region of their own.

Real bridge_impl.lua under tests/lua/mock_ardour.lua (beats session-absolute).
"""
import pytest

from .luaharness import call, requires_lua, run_script

TPB = 1920


def note(pitch, start, length=0.5, velocity=100):
    return {"pitch": pitch, "start_beat": start, "length_beats": length,
            "velocity": velocity, "channel": 0}


EIGHT = [note(60 + i, float(i)) for i in range(8)]       # one per beat, 0-7, pitches 60-67


def heard(step):
    return sorted((n["pitch"], n["start_beat"]) for n in step.result["notes"])


def regions_of(step, track="Chords"):
    return sorted((r["pos"] / TPB, r["length_ticks"] / TPB) for r in step.track(track)["regions"])


FIRST = [(60 + i, float(i)) for i in range(4)]
SECOND = [(64 + i, float(4 + i)) for i in range(4)]


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_edits_inside_one_half_stay_in_that_half(tmp_path, ardour):
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": EIGHT}),
        call("split_region", {"track_id": "Chords", "region_index": 0, "at_beat": 4}),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(72, 1.5)]}),
        call("get_midi_notes", {"track_id": "Chords"}),
        call("replace_midi_notes", {"track_id": "Chords", "start_beat": 4, "end_beat": 8,
                                    "notes": [note(50, 6)]}),
        call("get_midi_notes", {"track_id": "Chords"}),
    ], ardour=ardour)
    for s in steps:
        assert s.error is None, s.response
    assert heard(steps[3]) == sorted(FIRST + SECOND + [(72, 1.5)])
    assert heard(steps[5]) == sorted(FIRST + [(72, 1.5), (50, 6.0)])


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_removed_half_does_not_come_back_when_the_other_half_needs_room(tmp_path, ardour):
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": EIGHT}),
        call("split_region", {"track_id": "Chords", "region_index": 0, "at_beat": 4}),
        call("remove_region", {"track_id": "Chords", "region_index": 1}),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(84, 5)]}),
        call("get_midi_notes", {"track_id": "Chords"}),
        call("undo"),
        call("get_midi_notes", {"track_id": "Chords"}),
        call("undo"),
        call("get_midi_notes", {"track_id": "Chords"}),
    ], ardour=ardour)
    made, split, rm, ins, notes, u1, n1, u2, n2 = steps
    for s in steps:
        assert s.error is None, s.response
    assert heard(notes) == sorted(FIRST + [(84, 5.0)])
    # the first half kept its size; the hit got a region of its own from beat 4
    assert regions_of(ins) == [(0, 4), (4, 4)]
    assert ins.result["inserted"] == 1
    assert ins.result.get("new_region_past_hidden") == 1
    assert heard(n1) == sorted(FIRST)
    assert regions_of(u1) == [(0, 4)]
    assert heard(n2) == sorted(FIRST + SECOND)


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_moved_half_is_not_played_twice_and_new_notes_do_not_echo_in_it(tmp_path, ardour):
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": EIGHT}),
        call("split_region", {"track_id": "Chords", "region_index": 0, "at_beat": 4}),
        call("move_region", {"track_id": "Chords", "region_index": 1, "to_beat": 12}),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(84, 5)]}),
        call("get_midi_notes", {"track_id": "Chords"}),
        call("undo"),
        call("get_midi_notes", {"track_id": "Chords"}),
    ], ardour=ardour)
    for s in steps:
        assert s.error is None, s.response
    moved = [(p, b + 8) for p, b in SECOND]
    assert heard(steps[4]) == sorted(FIRST + moved + [(84, 5.0)])
    assert regions_of(steps[3]) == [(0, 4), (4, 4), (12, 4)]
    assert heard(steps[6]) == sorted(FIRST + moved)
    assert regions_of(steps[5]) == [(0, 4), (12, 4)]


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_a_copy_of_a_half_does_not_grow_over_the_other_halfs_notes(tmp_path, ardour):
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": EIGHT}),
        call("split_region", {"track_id": "Chords", "region_index": 0, "at_beat": 4}),
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 1,
                                  "at_beat": 16}),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(84, 21)]}),
        call("get_midi_notes", {"track_id": "Chords"}),
    ], ardour=ardour)
    for s in steps:
        assert s.error is None, s.response
    copy = [(p, b + 16) for p, b in FIRST]
    assert heard(steps[4]) == sorted(FIRST + SECOND + copy + [(84, 21.0)])


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_a_note_crossing_into_hidden_source_is_cut_at_the_region_end(tmp_path, ardour):
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": EIGHT}),
        call("split_region", {"track_id": "Chords", "region_index": 0, "at_beat": 4}),
        call("remove_region", {"track_id": "Chords", "region_index": 1}),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(84, 3, length=2)]}),
        call("get_midi_notes", {"track_id": "Chords"}),
    ], ardour=ardour)
    for s in steps:
        assert s.error is None, s.response
    assert heard(steps[4]) == sorted(FIRST + [(84, 3.0)])
    n84 = next(n for n in steps[4].result["notes"] if n["pitch"] == 84)
    assert n84["length_beats"] == 1
    assert regions_of(steps[3]) == [(0, 4)]
    assert steps[3].result.get("tails_cut_at_hidden") == 1


@requires_lua
def test_a_plain_region_still_grows_to_fit_new_notes(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": EIGHT}),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(84, 9)]}),
    ])
    assert steps[1].error is None, steps[1].response
    assert regions_of(steps[1]) == [(0, 12)]
    assert not steps[1].result.get("new_region_past_hidden")


# ---------------- tools on the Python mock ----------------

from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.tools.core import registry


def _ctx():
    b = MockBridge()
    tid, _ = b.create_midi_track("Keys")
    ctx = ToolContext(bridge=b)
    r = registry.execute("insert_midi_notes", {"track_id": tid, "notes": EIGHT}, ctx)
    assert not r.get("error"), r
    return tid, ctx


def _x(ctx, tool, tid, **kw):
    r = registry.execute(tool, {"track_id": tid, **kw}, ctx)
    assert not r.get("error"), r
    return r


def _mock_heard(ctx, tid):
    return sorted((n["pitch"], n["start_beat"]) for n in _x(ctx, "get_midi_notes", tid)["notes"])


def _mock_regs(ctx, tid):
    return [(g["position_beat"], g["length_beats"]) for g in _x(ctx, "list_regions", tid)["regions"]]


def test_mock_hit_after_a_removed_half_gets_its_own_region_and_says_why():
    tid, ctx = _ctx()
    _x(ctx, "split_region", tid, region_index=0, at_beat=4)
    _x(ctx, "remove_region", tid, region_index=1)
    r = _x(ctx, "insert_midi_notes", tid, notes=[note(84, 5)])
    assert r["new_regions"] == 1 and "split" in r["region_note"]
    assert _mock_regs(ctx, tid) == [(0, 4), (4, 4)]
    assert _mock_heard(ctx, tid) == sorted(FIRST + [(84, 5.0)])
    registry.execute("undo", {}, ctx)
    assert _mock_regs(ctx, tid) == [(0, 4)]


def test_mock_tail_into_a_removed_half_is_cut_at_the_split():
    tid, ctx = _ctx()
    _x(ctx, "split_region", tid, region_index=0, at_beat=4)
    _x(ctx, "remove_region", tid, region_index=1)
    r = _x(ctx, "insert_midi_notes", tid, notes=[note(84, 3, length=2)])
    assert r["tails_cut"] == 1
    assert _mock_regs(ctx, tid) == [(0, 4)]
    n84 = next(n for n in _x(ctx, "get_midi_notes", tid)["notes"] if n["pitch"] == 84)
    assert n84["length_beats"] == 1


def test_mock_plain_region_still_grows_and_says_nothing():
    tid, ctx = _ctx()
    r = _x(ctx, "insert_midi_notes", tid, notes=[note(84, 9)])
    assert "region_note" not in r
    assert _mock_regs(ctx, tid) == [(0, 12)]
