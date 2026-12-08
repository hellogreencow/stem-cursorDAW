"""Stable region ids: list_regions gives each region Ardour's own id
(PBD::ID), and move_region / duplicate_region / get_midi_notes take it.

Indexes are positions in timeline order, so they shift whenever a move or a
copy changes the order: after "move copy 2 to the end", what was index 3 is
index 2, and a stale index moves the wrong region. These tests pin the id
path down against the real bridge_impl.lua under tests/lua/mock_ardour.lua,
and the tool layer on MockBridge. 120 bpm, 48 kHz: one beat = 24000 samples.
"""
import pytest

from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.tools.core import registry

from .luaharness import call, requires_lua, run_script, user
from .test_ardour_bridge_replace import RecordingBridge

BEAT = 24000


def note(pitch, start, length=1.0, velocity=100):
    return {"pitch": pitch, "start_beat": start, "length_beats": length,
            "velocity": velocity, "channel": 0}


# a 4-beat loop drawn by hand, two notes in it
LOOP = [
    user("draw_region", track="Chords", samples=4 * BEAT),
    call("insert_midi_notes", {"track_id": "Chords",
                               "notes": [note(60, 0.0), note(64, 2.0)]}),
]


def layout(step):
    """[(position_beat, region_id)] in timeline order."""
    return [(r["position_beat"], r["region_id"]) for r in step.result["regions"]]


def clean(step):
    h = step.state["history"]
    return h["open"] == "" and h["warnings"] == []


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_list_regions_gives_every_region_its_own_id(tmp_path, ardour):
    steps, _ = run_script(tmp_path, LOOP + [
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 3}),
        call("get_regions", {"track_id": "Chords"}),
    ], ardour=ardour)
    dup, regs = steps[2], steps[3]
    assert dup.error is None, dup.response
    ids = [rid for _, rid in layout(regs)]
    assert len(set(ids)) == 4 and all(isinstance(i, str) and i for i in ids)
    # the copies' ids come back from the copy itself, in timeline order
    assert dup.result["copy_region_ids"] == ids[1:]
    assert dup.result["region_id"] == ids[0]


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_a_stale_index_hits_the_wrong_region_and_the_id_does_not(tmp_path, ardour):
    """Loop at 0 and copies at 4, 8, 12. Move copy 1 (beat 4) to beat 20:
    the copy that was index 3 (beat 12) is index 2 now. By id, the next
    move still takes the beat-12 copy."""
    steps, _ = run_script(tmp_path, LOOP + [
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 3}),
    ], ardour=ardour)
    copies = steps[2].result["copy_region_ids"]
    steps, _ = run_script(tmp_path, LOOP + [
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 3}),
        call("move_region", {"track_id": "Chords", "region_id": copies[0], "to_beat": 20.0}),
        call("move_region", {"track_id": "Chords", "region_id": copies[2], "to_beat": 32.0}),
        call("get_regions", {"track_id": "Chords"}),
    ], ardour=ardour)
    m1, m2, regs = steps[3], steps[4], steps[5]
    assert m1.error is None and m2.error is None, (m1.response, m2.response)
    assert m1.result["region_id"] == copies[0]
    assert m1.result["region_index_before"] == 1 and m1.result["region_index_now"] == 3
    # the beat-12 copy was index 3 when the copies were made; it is index 2 now
    assert m2.result["region_index_before"] == 2
    assert m2.result["from_beat"] == 12.0 and m2.result["to_beat"] == 32.0
    pos = dict((rid, beat) for beat, rid in layout(regs))
    assert pos[copies[0]] == 20.0 and pos[copies[1]] == 8.0 and pos[copies[2]] == 32.0
    assert clean(regs)


@requires_lua
def test_the_id_wins_over_a_stale_index(tmp_path):
    steps, _ = run_script(tmp_path, LOOP + [
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 2}),
    ])
    copies = steps[2].result["copy_region_ids"]
    steps, _ = run_script(tmp_path, LOOP + [
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 2}),
        # index 0 is the original loop; the id names the last copy
        call("move_region", {"track_id": "Chords", "region_index": 0,
                             "region_id": copies[1], "to_beat": 16.0}),
        call("get_regions", {"track_id": "Chords"}),
    ])
    mv = steps[3]
    assert mv.error is None, mv.response
    assert mv.result["from_beat"] == 8.0 and mv.result["region_id"] == copies[1]
    assert [b for b, _ in layout(steps[4])] == [0.0, 4.0, 16.0]


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_ids_survive_a_move_and_its_undo(tmp_path, ardour):
    steps, _ = run_script(tmp_path, LOOP + [
        call("get_regions", {"track_id": "Chords"}),
        call("move_region", {"track_id": "Chords", "region_index": 0, "to_beat": 8.0}),
        call("get_regions", {"track_id": "Chords"}),
        call("undo"),
        call("get_regions", {"track_id": "Chords"}),
    ], ardour=ardour)
    (b0, id0), = layout(steps[2])
    assert layout(steps[4]) == [(8.0, id0)]
    assert steps[5].error is None, steps[5].response
    assert layout(steps[6]) == [(0.0, id0)]


@requires_lua
def test_ids_survive_ardours_own_undo_of_a_move(tmp_path):
    steps, _ = run_script(tmp_path, LOOP + [
        call("get_regions", {"track_id": "Chords"}),
        call("move_region", {"track_id": "Chords", "region_index": 0, "to_beat": 8.0}),
        user("ctrl_z"),
        call("get_regions", {"track_id": "Chords"}),
    ])
    (_, id0), = layout(steps[2])
    assert layout(steps[5]) == [(0.0, id0)]


@requires_lua
def test_an_undone_copy_is_gone_by_id_and_nothing_changes(tmp_path):
    steps, _ = run_script(tmp_path, LOOP + [
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 1}),
    ])
    copy_id = steps[2].result["copy_region_ids"][0]
    steps, _ = run_script(tmp_path, LOOP + [
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 1}),
        call("undo"),
        call("ping"),
        call("move_region", {"track_id": "Chords", "region_id": copy_id, "to_beat": 8.0}),
        call("duplicate_region", {"track_id": "Chords", "region_id": copy_id}),
    ])
    for s in steps[-2:]:
        assert s.error and f"no region with id {copy_id}" in s.error, s.response
        assert s.state["routes"] == steps[4].state["routes"]
        assert s.state["journal_depth"] == steps[4].state["journal_depth"]
        assert clean(s)


@requires_lua
def test_a_region_on_another_track_is_not_found_by_id(tmp_path):
    steps, _ = run_script(tmp_path, LOOP + [
        user("draw_region", track="Drums", samples=4 * BEAT),
        call("get_regions", {"track_id": "Drums"}),
    ])
    drums_id = steps[-1].result["regions"][0]["region_id"]
    steps, _ = run_script(tmp_path, LOOP + [
        user("draw_region", track="Drums", samples=4 * BEAT),
        call("move_region", {"track_id": "Chords", "region_id": drums_id, "to_beat": 8.0}),
    ])
    assert steps[-1].error and "no region with id" in steps[-1].error


@requires_lua
def test_neither_id_nor_index_is_refused(tmp_path):
    steps, _ = run_script(tmp_path, LOOP + [
        call("move_region", {"track_id": "Chords", "to_beat": 8.0}),
    ])
    assert steps[-1].error and "give region_id" in steps[-1].error


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_every_note_names_its_region_and_copies_differ(tmp_path, ardour):
    steps, _ = run_script(tmp_path, LOOP + [
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 1}),
        call("get_regions", {"track_id": "Chords"}),
        call("get_midi_notes", {"track_id": "Chords"}),
    ], ardour=ardour)
    (_, a), (_, b) = layout(steps[3])
    by_region = {}
    for n in steps[4].result["notes"]:
        by_region.setdefault(n["region_id"], []).append(n["start_beat"])
    assert sorted(by_region[a]) == [0.0, 2.0]
    assert sorted(by_region[b]) == [4.0, 6.0]


@requires_lua
def test_hidden_notes_name_their_region(tmp_path):
    """A copy laid on top of the loop buries the loop's notes; each hidden
    note says which region it is in."""
    steps, _ = run_script(tmp_path, LOOP + [
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "at_beat": 0.0}),
        call("get_regions", {"track_id": "Chords"}),
        call("get_midi_notes", {"track_id": "Chords", "include_hidden": True}),
    ])
    copy_id = steps[2].result["copy_region_ids"][0]
    ids = {r["region_id"] for r in steps[3].result["regions"]}
    (orig,) = ids - {copy_id}
    res = steps[4].result
    assert {n["region_id"] for n in res["notes"]} == {copy_id}
    assert {n["region_id"] for n in res["hidden_notes"]} == {orig}


# ----------------------------------------------------------------------
# the ArdourBridge client: what goes over the wire
# ----------------------------------------------------------------------

def test_client_sends_region_id_and_leaves_out_what_was_not_given():
    b = RecordingBridge(answers={
        "move_region": {"ok": True, "moved": True, "region_id": "4711", "action_id": "j1"},
        "duplicate_region": {"ok": True, "copies": 1, "copy_region_ids": ["4712"],
                             "action_id": "j2"},
    })
    b.move_region("Chords", None, 8.0, region_id="4711")
    b.duplicate_region("Chords", 2, times=2)
    assert b.calls[0] == ("move_region", {"track_id": "Chords", "region_id": "4711",
                                          "to_beat": 8.0})
    assert b.calls[1] == ("duplicate_region", {"track_id": "Chords", "region_index": 2,
                                               "times": 2})


def test_client_reads_an_empty_id_list_as_a_list():
    b = RecordingBridge(answers={"duplicate_region": {
        "ok": True, "copies": 0, "copy_region_ids": {}, "action_id": "j1"}})
    assert b.duplicate_region("Chords", 0)["copy_region_ids"] == []


def test_client_carries_region_id_on_notes():
    b = RecordingBridge(answers={"get_midi_notes": {"notes": [
        {"pitch": 60, "start_beat": 0.0, "length_beats": 1.0, "region_id": "9"}]}})
    (n,) = b.get_midi_notes("Chords")
    assert n.region_id == "9"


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


def _regions(ctx, tid):
    return registry.execute("list_regions", {"track_id": tid}, ctx)["regions"]


def test_tool_chat_flow_loop_to_four_copies_then_move_one_by_id():
    """"Loop it 4 times, then push the second copy out to bar 9, then make
    the third copy's last bar a fill": every step names regions by the ids
    the tools handed back, with no re-read in between."""
    ctx, tid = _ctx_with_loop()
    length = _regions(ctx, tid)[0]["length_beats"]
    dup = registry.execute("duplicate_region",
                           {"track_id": tid, "region_index": 0, "times": 3}, ctx)
    assert "error" not in dup, dup
    c1, c2, c3 = dup["copy_region_ids"]
    mv = registry.execute("move_region", {"track_id": tid, "region_id": c2,
                                          "to_beat": 32.0}, ctx)
    assert "error" not in mv, mv
    assert mv["from_beat"] == 2 * length and mv["region_id"] == c2
    # c3 shifted from index 3 to index 2, and its id still finds it
    regs = _regions(ctx, tid)
    assert [g["region_id"] for g in regs].index(c3) == 2
    read = registry.execute("get_midi_notes", {"track_id": tid, "region_id": c3}, ctx)
    assert read["region"]["region_id"] == c3
    assert sorted(n["start_beat"] for n in read["notes"]) == [3 * length, 3 * length + 2.0]
    # the fill goes into that copy only
    registry.execute("insert_midi_notes", {"track_id": tid, "notes": [
        {"pitch": 67, "start_beat": 3 * length + 3.5, "length_beats": 0.25}]}, ctx)
    read = registry.execute("get_midi_notes", {"track_id": tid, "region_id": c3}, ctx)
    assert sorted(n["pitch"] for n in read["notes"]) == [60, 64, 67]
    other = registry.execute("get_midi_notes", {"track_id": tid, "region_id": c1}, ctx)
    assert sorted(n["pitch"] for n in other["notes"]) == [60, 64]


def test_tool_ids_stay_put_through_undo():
    ctx, tid = _ctx_with_loop()
    (orig,) = [g["region_id"] for g in _regions(ctx, tid)]
    mv = registry.execute("move_region", {"track_id": tid, "region_id": orig,
                                          "to_beat": 8.0}, ctx)
    registry.execute("undo", {"action_id": mv["action_id"]}, ctx)
    assert [g["region_id"] for g in _regions(ctx, tid)] == [orig]
    dup = registry.execute("duplicate_region", {"track_id": tid, "region_id": orig}, ctx)
    registry.execute("undo", {"action_id": dup["action_id"]}, ctx)
    gone = registry.execute("move_region", {"track_id": tid,
                                            "region_id": dup["copy_region_ids"][0],
                                            "to_beat": 4.0}, ctx)
    assert "error" in gone and "no region with id" in gone["error"]
    # an undone copy's id is never handed out again
    again = registry.execute("duplicate_region", {"track_id": tid, "region_id": orig}, ctx)
    assert again["copy_region_ids"] != dup["copy_region_ids"]


def test_tool_needs_an_id_or_an_index_and_records_nothing_without():
    ctx, tid = _ctx_with_loop()
    depth = len(ctx.bridge._undo_stack)
    r = registry.execute("move_region", {"track_id": tid, "to_beat": 4.0}, ctx)
    assert "error" in r and "region_id" in r["error"]
    r = registry.execute("duplicate_region", {"track_id": tid, "region_id": "  "}, ctx)
    assert "error" in r
    assert len(ctx.bridge._undo_stack) == depth


def test_tool_unknown_region_id_on_read():
    ctx, tid = _ctx_with_loop()
    r = registry.execute("get_midi_notes", {"track_id": tid, "region_id": "nope"}, ctx)
    assert "error" in r and "no region with id nope" in r["error"]


def test_notes_differing_only_in_region_id_are_the_same_note():
    from stem.bridge.base import MidiNote
    assert MidiNote(60, 0.0, 1.0, region_id="a") == MidiNote(60, 0.0, 1.0, region_id="b")
