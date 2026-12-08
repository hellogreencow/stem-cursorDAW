"""Stacked MIDI regions: Stem reads and writes what Ardour actually plays.

Ardour's rule, read from MidiPlaylist::render and Playlist::region_is_audible_at
(identical in 8.12 and 9.8) and checked live by bouncing the track
(LIVE_ARDOUR.md, "Stacked MIDI regions"):

  * muted regions play nothing and hide nothing;
  * with every region above the bottom one transparent, or all on one layer,
    everything plays;
  * otherwise a note of a lower region plays only if no opaque region above
    covers its note-on; a note already sounding is cut where an opaque region
    above it starts. Regions are opaque by default.

Before this, get_midi_notes listed buried notes as if they played, a new note
went into whichever region STARTED last (which can be buried, so it was
silent), and replace_midi_notes deleted buried notes nobody could hear.

The mock layers regions the way Playlist::relayer does (tests/lua/mock_ardour.lua).
120 bpm, 48 kHz: one beat = 24000 samples.
"""
import pytest

from stem.agent.loop import ToolContext
from stem.bridge.base import MidiNote
from stem.bridge.mock import MockBridge
from stem.tools.core import registry

from .luaharness import call, requires_lua, run_script, user

BEAT = 24000


def note(pitch, start, length=1.0, velocity=100, channel=0):
    return {"pitch": pitch, "start_beat": start, "length_beats": length,
            "velocity": velocity, "channel": channel}


def heard(step):
    """What Stem says plays: (start, pitch, audible length)."""
    return sorted((round(n["start_beat"], 6), n["pitch"],
                   round(n.get("audible_length_beats", n["length_beats"]), 6))
                  for n in step.result["notes"])


def region_notes(step, track, pos_beats):
    """(session start, pitch) of the notes stored in the region at pos_beats."""
    for g in step.track(track)["regions"]:
        if g["pos"] == round(pos_beats * 1920):
            off = g["pos"] - g["start"]
            return sorted((round((n["start"] + off) / 1920, 6), n["pitch"]) for n in g["notes"])
    raise AssertionError(f"no region at beat {pos_beats}")


LOOP = [note(36, 0), note(36, 4), note(60, 6, 4), note(36, 8), note(36, 12)]


def stacked(extra=()):
    """The live layout: a 16-beat loop, and a 4-beat region the user put on
    top of it at beat 8 (added last, so Ardour layers it above)."""
    return [
        user("draw_region", track="Chords", samples=16 * BEAT, position_beats=0),
        call("insert_midi_notes", {"track_id": "Chords", "notes": LOOP}),
        user("stack_region", track="Chords", position_beats=8, length_beats=4,
             notes=[[72, 8, 1], [72, 10, 1]]),
        *extra,
    ]


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_read_leaves_out_buried_notes_and_cuts_ringing_ones(tmp_path, ardour):
    """Live on 8.12 and 9.8, the bounce of this layout was
    36@0 36@4 60@6/2 36@12 72@8 72@10: 36@8 is silent, 60 is cut at 8."""
    steps, _ = run_script(tmp_path, stacked([
        call("get_midi_notes", {"track_id": "Chords"}),
        call("get_midi_notes", {"track_id": "Chords", "include_hidden": True}),
    ]), ardour=ardour)
    plain, full = steps[3], steps[4]
    assert plain.error is None, plain.response
    assert heard(plain) == [(0, 36, 1), (4, 36, 1), (6, 60, 2), (8, 72, 1),
                            (10, 72, 1), (12, 36, 1)]
    assert plain.result["hidden"] == 1
    cut = [n for n in plain.result["notes"] if n["pitch"] == 60][0]
    assert cut["length_beats"] == pytest.approx(4)       # stored length kept
    assert cut["audible_length_beats"] == pytest.approx(2)
    assert "hidden_notes" not in plain.result
    (h,) = full.result["hidden_notes"]
    assert (h["pitch"], h["start_beat"]) == (36, 8)
    assert "beat 8" in h["hidden_by"] and h["region_beat"] == 0


@requires_lua
def test_a_note_starting_under_the_region_above_is_silent_whole(tmp_path):
    """Its note-on is dropped, and its note-off with it: the part that sticks
    out past the region above does not play either (live: 48@11 for 3 beats
    under a region ending at 12 was missing from the bounce)."""
    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Chords", samples=16 * BEAT, position_beats=0),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(48, 11, 3), note(40, 14)]}),
        user("stack_region", track="Chords", position_beats=8, length_beats=4, notes=[[72, 8, 1]]),
        call("get_midi_notes", {"track_id": "Chords"}),
    ])
    assert heard(steps[3]) == [(8, 72, 1), (14, 40, 1)]
    assert steps[3].result["hidden"] == 1


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_insert_goes_into_the_region_that_plays(tmp_path, ardour):
    """Lower to Bottom on the short region: the loop now covers it. A note at
    beat 9 used to go into the short region (it starts last) and was silent;
    live, the old bridge's note was missing from the bounce."""
    steps, _ = run_script(tmp_path, stacked([
        user("region_set", track="Chords", position_beats=8, lower_to_bottom=True),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(84, 9)]}),
        call("get_midi_notes", {"track_id": "Chords"}),
    ]), ardour=ardour)
    ins, got = steps[4], steps[5]
    assert ins.error is None, ins.response
    assert (9, 84) in region_notes(ins, "Chords", 0)
    assert (9, 84) not in region_notes(ins, "Chords", 8)
    assert (9, 84, 1) in heard(got)
    # the loop is on top now: its 36@8 plays again and the short region is buried
    assert got.result["hidden"] == 2


@requires_lua
def test_insert_still_goes_on_top_when_the_later_region_is_on_top(tmp_path):
    steps, _ = run_script(tmp_path, stacked([
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(84, 9)]}),
    ]))
    assert (9, 84) in region_notes(steps[3], "Chords", 8)


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_replace_leaves_buried_notes_alone(tmp_path, ardour):
    """Clearing beats 8-12 removes what plays there, not what is buried: the
    edit tools never see buried notes, so deleting them would destroy music
    the user gets back when they move the region on top."""
    steps, _ = run_script(tmp_path, stacked([
        user("region_set", track="Chords", position_beats=8, lower_to_bottom=True),
        call("replace_midi_notes", {"track_id": "Chords", "notes": [],
                                    "start_beat": 8.0, "end_beat": 12.0}),
        call("undo", {}),
    ]), ardour=ardour)
    rep = steps[4]
    assert rep.error is None, rep.response
    assert rep.result["removed"] == 1 and rep.result["hidden_left"] == 2
    assert region_notes(rep, "Chords", 8) == [(8, 72), (10, 72)]
    assert (8, 36) not in region_notes(rep, "Chords", 0)
    assert (8, 36) in region_notes(steps[5], "Chords", 0)


@requires_lua
def test_read_modify_write_keeps_a_cut_note_whole(tmp_path):
    """The edit tools write back what they read. A cut note must go back with
    its stored length, unchanged, not shortened to what plays."""
    steps, _ = run_script(tmp_path, stacked([
        call("replace_midi_notes", {"track_id": "Chords", "start_beat": 0.0, "end_beat": 16.0,
                                    "notes": [note(36, 0), note(36, 4), note(60, 6, 4), note(72, 8),
                                              note(72, 10), note(36, 12)]}),
    ]))
    rep = steps[3]
    assert rep.error is None, rep.response
    assert rep.result["removed"] == 0 and rep.result["unchanged"] == 6
    assert rep.result["hidden_left"] == 1
    assert region_notes(rep, "Chords", 0) == [(0, 36), (4, 36), (6, 60), (8, 36), (12, 36)]


@requires_lua
def test_transparent_region_on_top_hides_nothing(tmp_path):
    steps, _ = run_script(tmp_path, stacked([
        user("region_set", track="Chords", position_beats=8, opaque=False),
        call("get_midi_notes", {"track_id": "Chords"}),
    ]))
    got = steps[4]
    assert got.result["hidden"] == 0
    assert (8, 36, 1) in heard(got) and (6, 60, 4) in heard(got)


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_muted_region_plays_nothing_and_hides_nothing(tmp_path, ardour):
    steps, _ = run_script(tmp_path, stacked([
        user("region_set", track="Chords", position_beats=8, lower_to_bottom=True),
        user("region_set", track="Chords", position_beats=0, muted=True),
        call("get_midi_notes", {"track_id": "Chords", "include_hidden": True}),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(85, 2)]}),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(86, 9)]}),
    ]), ardour=ardour)
    got, refused, ins = steps[5], steps[6], steps[7]
    assert heard(got) == [(8, 72, 1), (10, 72, 1)]
    assert got.result["hidden"] == 5
    assert all(h["hidden_by"] == "its region is muted" for h in got.result["hidden_notes"])
    # only the muted loop is at beat 2: refused, nothing changed
    assert refused.error and "muted" in refused.error
    assert (2, 85) not in region_notes(refused, "Chords", 0)
    assert refused.state["journal_depth"] == got.state["journal_depth"]
    # at beat 9 the short region plays (the muted loop above it does not count)
    assert ins.error is None, ins.response
    assert (9, 86) in region_notes(ins, "Chords", 8)


@requires_lua
def test_list_regions_reports_layering(tmp_path):
    steps, _ = run_script(tmp_path, stacked([
        call("get_regions", {"track_id": "Chords"}),
    ]))
    regs = steps[3].result["regions"]
    assert [(g["position_beat"], g["layer"], g["hidden_notes"]) for g in regs] == [(0, 0, 1), (8, 1, 0)]
    assert all(g["opaque"] is True and g["muted"] is False for g in regs)


@requires_lua
def test_one_layer_plays_everything(tmp_path):
    """Regions that do not overlap share layer 0 and all play."""
    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Chords", samples=4 * BEAT, position_beats=0),
        user("stack_region", track="Chords", position_beats=4, length_beats=4, notes=[[72, 5, 1]]),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(36, 1)]}),
        call("get_regions", {"track_id": "Chords"}),
        call("get_midi_notes", {"track_id": "Chords"}),
    ])
    assert [g["layer"] for g in steps[3].result["regions"]] == [0, 0]
    assert heard(steps[4]) == [(1, 36, 1), (5, 72, 1)]


# ---------- the tool layer ----------

class LayeredBridge(MockBridge):
    """MockBridge with a fixed hidden list and region counts, to drive the
    tool layer the way ArdourBridge does."""

    def __init__(self):
        super().__init__()
        self.hidden = []
        self.hidden_per_region = [0]

    def get_hidden_midi_notes(self, track_id):
        return list(self.hidden)

    def get_regions(self, track_id):
        regs = super().get_regions(track_id)
        for g, h in zip(regs, self.hidden_per_region):
            g["hidden_notes"] = h
        return regs


def test_tool_reports_hidden_count_and_lists_on_request():
    b = LayeredBridge()
    ctx = ToolContext(bridge=b)
    tid, _ = b.create_midi_track("Keys")
    b.notes[tid] = [MidiNote(60, 6.0, 4.0, audible_length_beats=2.0)]
    b.hidden = [{"pitch": 36, "start_beat": 8.0, "length_beats": 1.0, "velocity": 100,
                 "hidden_by": "under the region at beat 8 (layer 1)", "region_beat": 0.0}]
    r = registry.execute("get_midi_notes", {"track_id": tid}, ctx)
    assert r["hidden"] == 1 and "hidden_note" in r and "hidden_notes" not in r
    assert r["notes"][0]["audible_length_beats"] == 2.0
    r = registry.execute("get_midi_notes", {"track_id": tid, "include_hidden": True}, ctx)
    assert r["hidden_notes"][0]["hidden_by"].startswith("under the region")


def test_tool_with_nothing_hidden_says_nothing_extra():
    b = MockBridge()
    ctx = ToolContext(bridge=b)
    tid, _ = b.create_midi_track("Keys")
    b.insert_midi_notes(tid, [MidiNote(60, 0.0, 1.0)])
    r = registry.execute("get_midi_notes", {"track_id": tid}, ctx)
    assert set(r) == {"notes"} and "audible_length_beats" not in r["notes"][0]


def test_copy_that_buries_notes_says_so():
    b = LayeredBridge()
    ctx = ToolContext(bridge=b)
    tid, _ = b.create_midi_track("Keys")
    b.insert_midi_notes(tid, [MidiNote(60, 0.0, 1.0), MidiNote(62, 2.0, 1.0)])
    real = b.duplicate_region

    def dup(*a, **k):
        out = real(*a, **k)
        b.hidden_per_region = [0, 2]
        return out
    b.duplicate_region = dup
    r = registry.execute("duplicate_region", {"track_id": tid, "region_index": 0, "times": 1}, ctx)
    assert r["notes_now_hidden"] == 2 and "no longer play" in r["layering_note"]
