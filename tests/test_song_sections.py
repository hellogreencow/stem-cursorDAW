"""Song sections: a part that comes in later, a pickup before it, and a
marker per section.

LIVE (2026-10-17, stock Ardour 8.12 and 9.8, LIVE_ARDOUR.md "Song sections"):
"bring the bass in at bar 5" (insert_bassline start_beat 16) made a region
from beat 0 to 32 with 16 empty beats in front, so duplicate_region copied
that silence with every loop and the bass and drums dropped out for whole
sections. And the fourth and fifth markers of Intro / Verse / Chorus / Drop /
Outro were added but left as "mark1", "mark2", reported as failures and not
undoable, because Location:id () reads back as junk in both versions.

Real bridge_impl.lua under tests/lua/mock_ardour.lua (120 bpm, 48 kHz: one
beat = 24000 samples; region "pos" in ticks), and the Python MockBridge.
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


def regions_of(step, track):
    return sorted((r["pos"], r["length"]) for r in step.track(track)["regions"])


def clean(step):
    h = step.state["history"]
    return h["open"] == "" and h["warnings"] == []


VERSE_BASS = [note(36 + (i % 4), 16.0 + i, 0.9) for i in range(8)]     # bars 5-6


# ---------------- the bridge (real Lua) ----------------

@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_a_part_that_comes_in_at_bar_5_gets_a_region_from_bar_5(tmp_path, ardour):
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": VERSE_BASS}),
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 2}),
        call("undo"),
        call("undo"),
    ], ardour=ardour)
    made, dup, undo_dup, undo_made = steps
    assert made.error is None, made.response
    assert regions_of(made, "Chords") == [(16 * TPB, 8 * BEAT)]
    assert clean(made)
    # the copies follow the music, not 16 beats of silence in front of it
    assert dup.error is None, dup.response
    assert dup.result["copy_start_beats"] == [24, 32]
    assert regions_of(dup, "Chords") == [(16 * TPB, 8 * BEAT), (24 * TPB, 8 * BEAT),
                                         (32 * TPB, 8 * BEAT)]
    assert undo_dup.error is None and undo_made.error is None
    assert regions_of(undo_made, "Chords") == []
    assert clean(undo_made)


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_a_new_region_starts_on_the_bar_line_before_its_first_note(tmp_path, ardour):
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(60, 13.5, 0.5)]}),
    ], ardour=ardour)
    assert steps[0].error is None, steps[0].response
    assert regions_of(steps[0], "Chords") == [(12 * TPB, 4 * BEAT)]


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_a_pickup_before_the_part_gets_its_own_region_and_one_undo(tmp_path, ardour):
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": VERSE_BASS}),
        call("ping"),
        call("insert_midi_notes", {"track_id": "Chords",
                                   "notes": [note(43, 15.0, 0.5), note(47, 15.5, 0.5),
                                             note(40, 18.0, 0.5)]}),
        call("undo"),
    ], ardour=ardour)
    before, pickup, undone = steps[1], steps[2], steps[3]
    assert pickup.error is None, pickup.response
    assert regions_of(pickup, "Chords") == [(12 * TPB, 4 * BEAT), (16 * TPB, 8 * BEAT)]
    assert clean(pickup)
    assert undone.error is None, undone.response
    assert undone.state["routes"] == before.state["routes"]
    assert clean(undone)


@requires_lua
def test_a_lead_in_region_ends_where_the_first_region_starts(tmp_path):
    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Chords", samples=4 * BEAT, position_beats=6.0),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(60, 5.0, 2.0)]}),
    ])
    assert steps[1].error is None, steps[1].response
    assert regions_of(steps[1], "Chords") == [(4 * TPB, 2 * BEAT), (6 * TPB, 4 * BEAT)]


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_five_section_markers_each_keep_their_name_and_undo(tmp_path, ardour):
    names = ["Intro", "Verse", "Chorus", "Drop", "Outro"]
    script = [call("add_marker", {"name": n, "position_seconds": 8.0 * i})
              for i, n in enumerate(names)]
    script += [call("undo"), call("get_session_overview")]
    steps, _ = run_script(tmp_path, script, ardour=ardour)
    for s in steps[:5]:
        assert s.error is None, s.response
        assert s.result["named"] is True and s.result["undoable"] is True
    assert steps[5].error is None, steps[5].response
    marks = [m["name"] for m in steps[6].result["markers"]]
    assert marks == names[:4]


# ---------------- the Python mock does the same ----------------

def _ctx():
    b = MockBridge()
    b.create_midi_track("Bass")
    tid = next(t for t in b.tracks if b.tracks[t].name == "Bass")
    return tid, ToolContext(bridge=b)


def test_mock_bassline_at_bar_5_loops_from_bar_5():
    tid, ctx = _ctx()
    r = registry.execute("insert_bassline", {"track_id": tid, "key": "C",
                                             "progression": "I_V_vi_IV",
                                             "start_beat": 16}, ctx)
    assert not r.get("error"), r
    regs = registry.execute("list_regions", {"track_id": tid}, ctx)["regions"]
    assert [(g["position_beat"], g["length_beats"]) for g in regs] == [(16, 16)]
    dup = registry.execute("duplicate_region", {"track_id": tid, "region_index": 0,
                                                "times": 2}, ctx)
    assert dup["copy_start_beats"] == [32, 48]


def test_mock_pickup_before_the_part_gets_its_own_region():
    tid, ctx = _ctx()
    registry.execute("insert_midi_notes", {"track_id": tid, "notes": VERSE_BASS}, ctx)
    registry.execute("insert_midi_notes", {"track_id": tid,
                                           "notes": [note(43, 15.0, 0.5)]}, ctx)
    regs = registry.execute("list_regions", {"track_id": tid}, ctx)["regions"]
    assert [(g["position_beat"], g["length_beats"]) for g in regs] == [(12, 4), (16, 8)]
