"""Arrangement primitives: get_regions, move_region, duplicate_region.

Run against the real bridge_impl.lua under tests/lua/mock_ardour.lua, which
models Region::set_position, RegionFactory.clone_region (fork = own source,
no fork = shared source) and Playlist:add_region at a position. 120 bpm,
48 kHz: one beat = 24000 samples.
"""
import pytest

from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.tools.core import registry

from .luaharness import call, requires_lua, run_script, user

TPB = 1920
BEAT = 24000


def note(pitch, start, length=1.0, velocity=100):
    return {"pitch": pitch, "start_beat": start, "length_beats": length,
            "velocity": velocity, "channel": 0}


def notes_of(step):
    return sorted((round(n["start_beat"], 6), n["pitch"]) for n in step.result["notes"])


def regions_of(step, track):
    return [(r["pos"], r["length"]) for r in step.track(track)["regions"]]


LOOP = [
    user("draw_region", track="Chords", samples=4 * BEAT),
    call("insert_midi_notes", {"track_id": "Chords",
                               "notes": [note(60, 0.0), note(64, 2.0)]}),
]


def clean(step):
    h = step.state["history"]
    return h["open"] == "" and h["warnings"] == []


@requires_lua
def test_get_regions_lists_them_in_position_order(tmp_path):
    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Chords", samples=4 * BEAT, position_beats=8.0),
        user("draw_region", track="Chords", samples=2 * BEAT, position_beats=1.0),
        call("get_regions", {"track_id": "Chords"}),
    ])
    regs = steps[-1].result["regions"]
    assert [(r["index"], r["position_beat"], r["length_beats"]) for r in regs] == \
        [(0, 1.0, 2.0), (1, 8.0, 4.0)]
    assert all(r["kind"] == "midi" for r in regs)


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_duplicate_a_loop_into_an_arrangement_and_undo(tmp_path, ardour):
    """Four copies end to end after a 5-beat loop (4 + 1 headroom from the
    insert): beats 5, 10, 15, 20. Notes read back at every copy. One undo
    removes all four copies and nothing else. Works on 8.x too: copying
    needs no MidiTimeAxisView."""
    steps, calls = run_script(tmp_path, LOOP + [
        call("get_regions", {"track_id": "Chords"}),
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 4}),
        call("get_midi_notes", {"track_id": "Chords"}),
        call("undo"),
        call("get_midi_notes", {"track_id": "Chords"}),
    ], ardour=ardour)
    loop_len = steps[2].result["regions"][0]["length_beats"]
    dup = steps[3]
    assert dup.error is None, dup.response
    assert dup.result["copies"] == 4
    assert dup.result["copy_start_beats"] == [loop_len * k for k in (1, 2, 3, 4)]
    expected = sorted((loop_len * k + b, p) for k in range(5) for (b, p) in ((0.0, 60), (2.0, 64)))
    assert notes_of(steps[4]) == expected
    assert "clone_region fork=true" in calls
    assert notes_of(steps[6]) == [(0.0, 60), (2.0, 64)]
    assert len(steps[6].track("Chords")["regions"]) == 1
    assert clean(steps[6])


@requires_lua
def test_independent_copies_take_their_own_edits(tmp_path):
    """The point of fork=true: a fill written into the last copy lands in
    that copy only, at its session beat. (The loop is 4 beats: copies at 4
    and 8.)"""
    steps, _ = run_script(tmp_path, LOOP + [
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 2}),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(72, 11.0, 0.5)]}),
        call("get_midi_notes", {"track_id": "Chords"}),
    ])
    ins, got = steps[3], steps[4]
    assert ins.error is None, ins.response
    assert ins.result["region_start_beats"] == [8.0]
    assert notes_of(got) == [(0.0, 60), (2.0, 64), (4.0, 60), (6.0, 64),
                             (8.0, 60), (10.0, 64), (11.0, 72)]


@requires_lua
def test_copies_are_found_on_the_playlist_not_through_the_clone_object(tmp_path):
    """Live 8.12/9.8: for a MIDI clone, the object passed to add_region is
    not the region that lands on the playlist (the mock models this).
    Tracking the passed object reported a false failure and, worse, its
    rollback could not find the copies and left them behind."""
    steps, calls = run_script(tmp_path, LOOP + [
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 2}),
    ])
    assert steps[-1].error is None, steps[-1].response
    assert [r["pos"] for r in steps[-1].track("Chords")["regions"]] == [0, 4 * TPB, 8 * TPB]
    assert "clone_region fork=true" in calls


@requires_lua
def test_replace_leaves_notes_it_writes_back_unchanged_in_their_region(tmp_path):
    """The keep-list the edit tools send: a note removed and written back
    identical stays in its own region (live: a quantize over stacked
    regions had moved untouched notes into one region)."""
    steps, _ = run_script(tmp_path, LOOP + [
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 1}),
        call("replace_midi_notes", {"track_id": "Chords", "start_beat": 0.0,
                                    "notes": [note(60, 0.0), note(64, 2.0), note(60, 4.0),
                                              note(65, 6.0)]}),
    ])
    rep = steps[-1]
    assert rep.error is None, rep.response
    assert rep.result["removed"] == 1 and rep.result["added"] == 1 and rep.result["unchanged"] == 3
    regs = rep.track("Chords")["regions"]
    assert [(n["start"], n["pitch"]) for n in regs[0]["notes"]] == [(0, 60), (2 * TPB, 64)]
    assert [(n["start"], n["pitch"]) for n in regs[1]["notes"]] == [(0, 60), (2 * TPB, 65)]


@requires_lua
def test_quantize_style_replace_spans_every_copy_in_one_undo(tmp_path):
    """replace over the whole track touches every region, as one action."""
    steps, _ = run_script(tmp_path, LOOP + [
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 1}),
        call("replace_midi_notes", {"track_id": "Chords", "start_beat": 0.0,
                                    "notes": [note(62, 1.0), note(62, 5.0)]}),
        call("get_midi_notes", {"track_id": "Chords"}),
        call("undo"),
        call("get_midi_notes", {"track_id": "Chords"}),
    ])
    rep = steps[3]
    assert rep.error is None, rep.response
    assert rep.result["removed"] == 4 and rep.result["regions_written"] == 2
    assert notes_of(steps[4]) == [(1.0, 62), (5.0, 62)]
    assert notes_of(steps[6]) == [(0.0, 60), (2.0, 64), (4.0, 60), (6.0, 64)]
    assert clean(steps[6])


@requires_lua
def test_growing_never_runs_into_the_next_region(tmp_path):
    """A note in the gap between two regions goes into the region before
    it, which may only grow up to the start of the next one."""
    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Chords", samples=2 * BEAT),
        user("draw_region", track="Chords", samples=2 * BEAT, position_beats=3.0),
        call("ping"),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(60, 2.5, 0.25)]}),
        call("get_regions", {"track_id": "Chords"}),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(61, 2.9, 1.0)]}),
    ])
    grown = steps[4].result["regions"]
    assert steps[3].error is None, steps[3].response
    assert grown[0]["end_beat"] == pytest.approx(3.0)   # clamped at the next region
    # 2.9 is inside the grown region now (ends 3.0): placed, not refused
    assert steps[5].error is None, steps[5].response

    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Chords", samples=2 * BEAT),
        user("draw_region", track="Chords", samples=2 * BEAT, position_beats=8.0),
        user("draw_region", track="Chords", samples=1 * BEAT, position_beats=2.5),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(60, 2.0, 0.25)]}),
        call("get_regions", {"track_id": "Chords"}),
    ])
    assert steps[-2].error is None, steps[-2].response
    assert steps[-1].result["regions"][0]["end_beat"] == pytest.approx(2.5)


@requires_lua
def test_move_region_moves_its_notes_with_it_and_undo_moves_back(tmp_path):
    steps, _ = run_script(tmp_path, LOOP + [
        call("move_region", {"track_id": "Chords", "region_index": 0, "to_beat": 8.0}),
        call("get_midi_notes", {"track_id": "Chords"}),
        call("undo"),
        call("get_midi_notes", {"track_id": "Chords"}),
    ])
    mv = steps[2]
    assert mv.error is None, mv.response
    assert mv.result["from_beat"] == 0.0 and mv.result["to_beat"] == 8.0
    assert notes_of(steps[3]) == [(8.0, 60), (10.0, 64)]
    assert notes_of(steps[5]) == [(0.0, 60), (2.0, 64)]
    assert clean(steps[5])


@requires_lua
def test_move_undo_refuses_after_the_user_moved_it_again(tmp_path):
    steps, _ = run_script(tmp_path, LOOP + [
        call("move_region", {"track_id": "Chords", "region_index": 0, "to_beat": 8.0}),
        user("move_region", track="Chords", to_beat=12.0),
        call("undo"),
    ])
    assert "has been moved since Stem moved it" in (steps[-1].error or str(steps[-1].result))


@requires_lua
@pytest.mark.parametrize("args, msg", [
    ({"region_index": 3, "to_beat": 1.0}, "no region 3 on that track"),
    ({"region_index": -1, "to_beat": 1.0}, "region_index must be a whole number"),
    ({"region_index": 0, "to_beat": -2}, "bad to_beat"),
])
def test_move_region_bad_arguments_change_nothing(tmp_path, args, msg):
    steps, _ = run_script(tmp_path, LOOP + [
        call("ping"),
        call("move_region", dict({"track_id": "Chords"}, **args)),
    ])
    assert steps[-1].error and msg in steps[-1].error
    assert steps[-1].state["routes"] == steps[-2].state["routes"]
    assert steps[-1].state["journal_depth"] == steps[-2].state["journal_depth"]
    assert clean(steps[-1])


@requires_lua
def test_duplicate_bad_times_changes_nothing(tmp_path):
    steps, _ = run_script(tmp_path, LOOP + [
        call("ping"),
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 0}),
    ])
    assert steps[-1].error and "times must be a whole number 1-64" in steps[-1].error
    assert steps[-1].state["routes"] == steps[-2].state["routes"]


# ----------------------------------------------------------------------
# the tools, on MockBridge
# ----------------------------------------------------------------------

def _ctx_with_loop():
    ctx = ToolContext(bridge=MockBridge())
    tid = registry.execute("create_midi_track", {"name": "Keys"}, ctx)["track_id"]
    registry.execute("insert_midi_notes", {"track_id": tid, "notes": [
        {"pitch": 60, "start_beat": 0.0, "length_beats": 1.0},
        {"pitch": 64, "start_beat": 2.0, "length_beats": 1.0}]}, ctx)
    return ctx, tid


def test_list_regions_tool():
    ctx, tid = _ctx_with_loop()
    r = registry.execute("list_regions", {"track_id": tid}, ctx)
    assert [(g["index"], g["position_beat"]) for g in r["regions"]] == [(0, 0.0)]
    assert r["regions"][0]["midi_notes"] == 2


def test_duplicate_region_tool_verifies_and_undoes():
    ctx, tid = _ctx_with_loop()
    length = registry.execute("list_regions", {"track_id": tid}, ctx)["regions"][0]["length_beats"]
    r = registry.execute("duplicate_region", {"track_id": tid, "region_index": 0, "times": 3}, ctx)
    assert r.get("copies") == 3, r
    assert any("notes 2 -> 8" in c for c in r["verified"]["changes"]), r["verified"]
    starts = sorted(n.start_beat for n in ctx.bridge.get_midi_notes(tid))
    assert starts == sorted(length * k + b for k in range(4) for b in (0.0, 2.0))
    u = registry.execute("undo", {"action_id": r["action_id"]}, ctx)
    assert sorted(n.start_beat for n in ctx.bridge.get_midi_notes(tid)) == [0.0, 2.0], u


def test_move_region_tool():
    ctx, tid = _ctx_with_loop()
    r = registry.execute("move_region", {"track_id": tid, "region_index": 0, "to_beat": 16}, ctx)
    assert "error" not in r, r
    assert sorted(n.start_beat for n in ctx.bridge.get_midi_notes(tid)) == [16.0, 18.0]
    regions = registry.execute("list_regions", {"track_id": tid}, ctx)["regions"]
    assert regions[0]["position_beat"] == 16.0


def test_region_tools_reject_bad_input_without_an_undo_entry():
    ctx, tid = _ctx_with_loop()
    depth = len(ctx.bridge._undo_stack)
    r = registry.execute("duplicate_region", {"track_id": tid, "region_index": 5}, ctx)
    assert "error" in r and "no region 5" in r["error"]
    assert len(ctx.bridge._undo_stack) == depth


# ----------------------------------------------------------------------
# region sizes end on a bar line (live 9.8, 2026-10-04)
# ----------------------------------------------------------------------

@requires_lua
def test_a_four_bar_progression_makes_a_four_bar_region_and_copies_land_on_bars(tmp_path):
    """Live 9.8: insert_chord_progression (16 beats) made a 17-beat region,
    so duplicate_region x3 put copies on 17, 34 and 51 instead of 16, 32, 48."""
    prog = [note(57 + i, 4.0 * i, 4.0) for i in range(4)]       # ends on beat 16
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": prog}),
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 3}),
    ], ardour="9")
    made, dup = steps
    assert made.error is None, made.response
    assert regions_of(made, "Chords") == [(0, 16 * BEAT)]
    assert dup.error is None, dup.response
    assert dup.result["copy_start_beats"] == [16, 32, 48]


@requires_lua
@pytest.mark.parametrize("end_beat, bars", [(1.0, 1), (4.0, 1), (4.5, 2), (13.0, 4)])
def test_new_region_rounds_up_to_whole_bars(tmp_path, end_beat, bars):
    # a note on beat 0 as well, so the region starts there (a new region
    # starts on the bar of its first note: test_song_sections.py)
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords",
                                   "notes": [note(48, 0.0, 0.5),
                                             note(60, end_beat - 0.5, 0.5)]}),
    ], ardour="9")
    assert regions_of(steps[0], "Chords") == [(0, bars * 4 * BEAT)]


@requires_lua
def test_growing_a_region_stops_at_the_next_bar_line(tmp_path):
    steps, _ = run_script(tmp_path, LOOP + [
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(67, 5.0)]}),
    ])
    assert regions_of(steps[-1], "Chords") == [(0, 8 * BEAT)]
