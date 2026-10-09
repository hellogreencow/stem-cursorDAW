"""Stock Ardour 8.x makes a track's first MIDI region itself.

Until 2026-10-09, insert_midi_notes on a fresh MIDI track in stock 8.x (the
Ardour that Debian 13 and most distros ship) refused: 8.x has no
MidiTimeAxisView Lua binding, and the user had to draw an empty region with
the mouse first. That was the first thing a new user hit ("make me a beat"
on a new track). The bridge now bounces the still-empty track
(Track:bounce_range, bound in 8.12 and 9.8), which gives an unplaced
whole-file MIDI region of exactly the length asked for, and places a clone of
it at 0 in one reversible command. Measured live on stock 8.12 (LIVE_ARDOUR.md,
2026-10-09).

Run against the real bridge_impl.lua under tests/lua/mock_ardour.lua at 120
bpm, 48 kHz: one beat = 24000 samples, 1920 ticks.
"""
from .luaharness import call, requires_lua, run_script, user

TPB = 1920
BEAT = 24000


def note(pitch, start, length=1.0, velocity=100):
    return {"pitch": pitch, "start_beat": start, "length_beats": length,
            "velocity": velocity, "channel": 0}


def regions(step, track="Chords"):
    return step.track(track)["regions"]


def timeline_notes(step, track="Chords"):
    out = []
    for r in regions(step, track):
        off = r["pos"] - r["start"]
        out += [((off + n["start"]) / TPB, n["pitch"]) for n in r["notes"]]
    return sorted(out)


def clean(step):
    h = step.state["history"]
    return h["open"] == "" and h["warnings"] == []


@requires_lua
def test_first_insert_on_stock_8_makes_a_whole_bar_region_by_bouncing(tmp_path):
    steps, calls = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords",
                                   "notes": [note(60, 0.0), note(64, 4.5)]}),
    ], ardour="8")
    ins = steps[0]
    assert ins.error is None, ins.response
    assert ins.result["inserted"] == 2
    assert ins.result["undoable"] is True
    # one region at 0, two whole bars (the notes end at 5.5 beats)
    [r] = regions(ins)
    assert (r["pos"], r["length_ticks"]) == (0, 8 * TPB)
    assert timeline_notes(ins) == [(0.0, 60), (4.5, 64)]
    # the bounce: no endpoint (the MIDI playlist itself), named after the
    # track, over exactly the samples of those two bars
    assert "Track:bounce_range 0..192000 endpoint=none name=Chords" in calls
    # placing it is ONE reversible command of its own, before the note diff
    # (commands cannot nest); the bounce itself writes no undo step
    assert ins.state["history"]["undo"] == ["Stem: create MIDI region", "Stem: insert notes"]
    assert calls.index("BEGIN:Stem: create MIDI region") < calls.index("COMMIT") \
        < calls.index("new_note_diff_command:Stem: insert notes")
    # a shared-source clone of the unplaced bounce, never the bounce itself
    assert "clone_region fork=false" in calls
    assert clean(ins)


@requires_lua
def test_undo_takes_the_new_region_back_off_the_track(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(36, 0.0)]}),
        call("undo"),
    ], ardour="8")
    undo = steps[-1]
    assert undo.error is None, undo.response
    assert undo.result["undone"] is True
    assert regions(undo) == []
    assert clean(undo)


@requires_lua
def test_undo_never_deletes_the_region_once_the_user_has_written_in_it(tmp_path):
    """The region Stem made is only Stem's to delete while it holds only
    Stem's notes: after a pencil edit, undo refuses and leaves both."""
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(36, 0.0)]}),
        user("add_note", track="Chords", pitch=38, start_beat=2.0),
        call("undo"),
    ], ardour="8")
    undo = steps[-1]
    assert undo.error or undo.result.get("undone") is not True, undo.response
    assert timeline_notes(undo) == [(0.0, 36), (2.0, 38)]


@requires_lua
def test_later_inserts_reuse_and_grow_the_region_without_bouncing_again(tmp_path):
    steps, calls = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(36, 0.0)]}),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(38, 9.0)]}),
        call("undo"),
    ], ardour="8")
    grown, undone = steps[1], steps[2]
    assert grown.error is None, grown.response
    assert sum(c.startswith("Track:bounce_range") for c in calls) == 1
    [r] = regions(grown)
    assert (r["pos"], r["length_ticks"]) == (0, 12 * TPB)
    assert timeline_notes(grown) == [(0.0, 36), (9.0, 38)]
    # undoing the second insert shrinks the region back and keeps the first note
    [r] = regions(undone)
    assert r["length_ticks"] == 4 * TPB
    assert timeline_notes(undone) == [(0.0, 36)]


@requires_lua
def test_a_bounce_that_comes_back_short_is_grown_to_the_bar(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(36, 3.0)]}),
        call("undo"),
    ], ardour="8", bounce_short=True)
    ins, undo = steps
    assert ins.error is None, ins.response
    [r] = regions(ins)
    assert r["length_ticks"] == 4 * TPB
    assert regions(undo) == []
    assert clean(undo)


@requires_lua
def test_ardour_9_keeps_the_editor_route_and_never_bounces(tmp_path):
    steps, calls = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(36, 0.0)]}),
    ], ardour="9")
    assert steps[0].error is None, steps[0].response
    assert any(c.startswith("MidiTimeAxisView:add_region") for c in calls)
    assert not any(c.startswith("Track:bounce_range") for c in calls)


@requires_lua
def test_the_new_region_reads_arranges_and_copies_like_a_drawn_one(tmp_path):
    """Live on 8.12 the placed clone is transparent (opaque=false), like the
    regions Stem draws on 9.x; reads, ids and copies treat it as any other."""
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Drums",
                                   "notes": [note(36, 0.0), note(38, 1.0), note(36, 2.0), note(38, 3.0)]}),
        call("get_regions", {"track_id": "Drums"}),
        call("duplicate_region", {"track_id": "Drums", "region_index": 0, "times": 3}),
        call("get_midi_notes", {"track_id": "Drums"}),
    ], ardour="8")
    listed, dup, got = steps[1], steps[2], steps[3]
    [reg] = listed.result["regions"]
    assert reg["region_id"] and reg["position_beat"] == 0.0 and reg["length_beats"] == 4.0
    assert regions(listed, "Drums")[0]["opaque"] is False
    assert dup.error is None, dup.response
    assert dup.result["copy_start_beats"] == [4.0, 8.0, 12.0]
    assert len(got.result["notes"]) == 16
