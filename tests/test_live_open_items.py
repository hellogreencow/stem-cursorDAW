"""The four items the live Ardour run left open (LIVE_ARDOUR.md,
"Confirmed but not fixed"), each pinned by a mock test:

  a) note times are source-relative: on a region that does not start at 0,
     Stem's "beat 0" played late and get_midi_notes read source beats;
  b) import_audio on a missing file answered ok/pending;
  c) quantize's verification said "7 notes changed in place" when 3 had;
  d) gain automation: with the fader's lane in Play, Ardour ignores
     set_value silently, and the bridge answered ok and journaled a change
     that never happened.

The mock models each from Ardour source and the live measurements (see
tests/lua/mock_ardour.lua). 120 bpm, 48 kHz: one beat = 24000 samples.
"""
import pytest

from stem.agent.loop import ToolContext
from stem.bridge.base import MidiNote
from stem.bridge.mock import MockBridge
from stem.tools.core import registry
from stem.tools.verification import diff, fingerprint

from .luaharness import FLUSH, call, requires_lua, run_script, user

TPB = 1920
BEAT = 24000          # samples per beat at the mock's 120 bpm / 48 kHz


def note(pitch, start, length=1.0, velocity=100, channel=0):
    return {"pitch": pitch, "start_beat": start, "length_beats": length,
            "velocity": velocity, "channel": channel}


def read_back(step):
    return sorted((round(n["start_beat"], 6), n["pitch"]) for n in step.result["notes"])


def clean(step):
    h = step.state["history"]
    return h["open"] == "" and h["warnings"] == []


# ----------------------------------------------------------------------
# (a) session-absolute note positions on regions that do not start at 0
# ----------------------------------------------------------------------

@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_insert_on_a_moved_region_lands_on_the_session_beat(tmp_path, ardour):
    """The live case: a hand-drawn region that starts 0.25 beats in."""
    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Chords", samples=8 * BEAT, position_beats=0.25),
        call("insert_midi_notes", {"track_id": "Chords",
                                   "notes": [note(60, 0.25), note(64, 1.0)]}),
        call("get_midi_notes", {"track_id": "Chords"}),
    ], ardour=ardour)
    ins, got = steps[1], steps[2]
    assert ins.error is None, ins.response
    assert ins.result["region_start_beat"] == pytest.approx(0.25)
    # the model holds SOURCE ticks: session beat 0.25 is source tick 0
    assert [(n["start"], n["pitch"]) for n in ins.notes("Chords")] == [(0, 60), (1440, 64)]
    # and reading back gives the session beats that were asked for
    assert read_back(got) == [(0.25, 60), (1.0, 64)]


@requires_lua
def test_trimmed_region_uses_position_minus_start(tmp_path):
    """Region at beat 4 showing its source from beat 1: session beat b is
    source beat b - 4 + 1."""
    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Chords", samples=8 * BEAT,
             position_beats=4.0, start_beats=1.0),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(60, 4.0), note(62, 6.5)]}),
        call("get_midi_notes", {"track_id": "Chords"}),
    ])
    assert steps[1].error is None, steps[1].response
    assert [n["start"] for n in steps[1].notes("Chords")] == [1 * TPB, round(3.5 * TPB)]
    assert read_back(steps[2]) == [(4.0, 60), (6.5, 62)]


@requires_lua
def test_notes_the_region_hides_are_not_reported_or_replaced(tmp_path):
    """Front-trimmed region (at beat 4, source from beat 1, 4 beats long): a
    source note at source beat 0 sits before the region's window, hidden and
    silent in Ardour. get_midi_notes does not report it, and a replace over
    the whole track leaves it alone (it is not Stem's to remove unseen)."""
    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Chords", samples=4 * BEAT,
             position_beats=4.0, start_beats=1.0),
        user("add_note", track="Chords", pitch=40, start_beat=3.0),   # source beat 0: hidden
        user("add_note", track="Chords", pitch=48, start_beat=5.0),   # source beat 2: visible
        call("get_midi_notes", {"track_id": "Chords"}),
        call("replace_midi_notes", {"track_id": "Chords", "notes": [note(50, 6.0)],
                                    "start_beat": 0.0}),
    ])
    assert read_back(steps[3]) == [(5.0, 48)]
    rep = steps[4]
    assert rep.error is None and rep.result["removed"] == 1, rep.response
    assert sorted((n["start"], n["pitch"]) for n in rep.notes("Chords")) == [(0, 40), (3 * TPB, 50)]


@requires_lua
def test_a_users_own_note_reads_back_at_its_session_beat(tmp_path):
    """A note the user drew at beat 5 on a region placed at beat 4 is
    reported at 5, not at 1 (the source beat)."""
    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Chords", samples=8 * BEAT, position_beats=4.0),
        user("add_note", track="Chords", pitch=48, start_beat=5.0),
        call("get_midi_notes", {"track_id": "Chords"}),
    ])
    assert read_back(steps[-1]) == [(5.0, 48)]
    assert steps[-1].result["positions_verified"] is True


@requires_lua
def test_note_before_the_region_gets_a_region_of_its_own(tmp_path):
    """Was refused ("move or extend that region to the left in Ardour
    first"). Since 2026-10-17 a note before every region gets a new region
    on its bar, ending where the first region starts; one undo takes the
    notes and that region away."""
    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Chords", samples=8 * BEAT, position_beats=4.0),
        call("ping"),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(60, 4.0), note(62, 1.0)]}),
        call("undo"),
    ])
    before, done, undone = steps[1], steps[2], steps[3]
    assert done.error is None, done.response
    regs = done.track("Chords")["regions"]
    assert sorted((r["pos"], r["length"]) for r in regs) == [(0, 4 * BEAT), (4 * TPB, 8 * BEAT)]
    assert clean(done)
    assert undone.error is None, undone.response
    assert undone.state["routes"] == before.state["routes"]
    assert clean(undone)


@requires_lua
def test_region_grows_measured_from_its_own_position(tmp_path):
    """A 4-beat region at beat 8 and a note ending at beat 12: it fits
    (needs 4 beats from the region's own start, already a whole bar), not
    12 beats measured from session zero. Growth goes to the next bar line."""
    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Chords", samples=4 * BEAT, position_beats=8.0),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(60, 11.0, 1.0)]}),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(62, 14.0, 1.0)]}),
        call("undo"),
    ])
    first, second, undone = steps[1], steps[2], steps[3]
    assert first.error is None and second.error is None, (first.response, second.response)
    region = lambda s: s.track("Chords")["regions"][0]
    assert region(first)["length"] == 4 * BEAT          # fits: no growth
    assert region(second)["length"] == 8 * BEAT         # end 15 - pos 8 = 7 -> 2 bars
    assert region(undone)["length"] == 4 * BEAT


@requires_lua
def test_replace_window_is_in_session_beats_and_undo_is_exact(tmp_path):
    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Chords", samples=8 * BEAT, position_beats=2.0),
        call("insert_midi_notes", {"track_id": "Chords",
                                   "notes": [note(60, 2.0), note(62, 3.0), note(64, 4.0)]}),
        call("replace_midi_notes", {"track_id": "Chords", "notes": [note(67, 3.0)],
                                    "start_beat": 3.0, "end_beat": 4.0}),
        call("get_midi_notes", {"track_id": "Chords"}),
        call("undo"),
        call("get_midi_notes", {"track_id": "Chords"}),
    ])
    rep = steps[2]
    assert rep.error is None, rep.response
    assert rep.result["removed"] == 1 and rep.result["added"] == 1
    assert read_back(steps[3]) == [(2.0, 60), (3.0, 67), (4.0, 64)]
    # stored at source ticks: session beat 2 is the region's first tick
    assert [n["start"] for n in steps[3].notes("Chords")] == [0, TPB, 2 * TPB]
    assert read_back(steps[5]) == [(2.0, 60), (3.0, 62), (4.0, 64)]
    assert clean(steps[5])


@requires_lua
def test_region_stem_creates_itself_is_unchanged(tmp_path):
    """Regions Stem makes sit at 0 with no offset: beats are what they were."""
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Drums", "notes": [note(36, 0.0), note(38, 1.5)]}),
        call("get_midi_notes", {"track_id": "Drums"}),
    ])
    assert [n["start"] for n in steps[0].notes("Drums")] == [0, round(1.5 * TPB)]
    assert read_back(steps[1]) == [(0.0, 36), (1.5, 38)]


# ----------------------------------------------------------------------
# (b) import_audio on a missing file is an error
# ----------------------------------------------------------------------

@requires_lua
@pytest.mark.parametrize("fork", [False, True])
def test_import_missing_file_raises_and_journals_nothing(tmp_path, fork):
    missing = str(tmp_path / "does-not-exist.wav")
    steps, calls = run_script(tmp_path, [
        call("ping"),
        call("import_audio", {"file_path": missing}),
    ], fork=fork)
    before, failed = steps
    assert failed.error and "no readable file" in failed.error, failed.response
    assert len(failed.state["routes"]) == len(before.state["routes"])
    assert failed.state["journal_depth"] == before.state["journal_depth"]
    assert "do_import" not in calls and "fork:import_audio_file" not in calls


# ----------------------------------------------------------------------
# (c) quantize reports how many notes it actually changed
# ----------------------------------------------------------------------

def test_quantize_verification_counts_only_the_notes_that_moved():
    ctx = ToolContext(bridge=MockBridge())
    tid = registry.execute("create_midi_track", {"name": "Keys"}, ctx)["track_id"]
    on_grid = [MidiNote(pitch=60 + i, start_beat=float(i), length_beats=0.5, velocity=100)
               for i in range(4)]
    off_grid = [MidiNote(pitch=70 + i, start_beat=i + 4.13, length_beats=0.5, velocity=100)
                for i in range(3)]
    ctx.bridge.insert_midi_notes(tid, on_grid + off_grid, 0.0)

    r = registry.execute("quantize", {"track_id": tid, "grid": 0.5}, ctx)

    assert r.get("notes_changed") == 3, r
    changes = r["verified"]["changes"]
    assert any("3 of 7 notes changed in place" in c for c in changes), changes
    assert not any(c.endswith(": 7 notes changed in place") for c in changes), changes


def test_diff_counts_duplicates_as_a_multiset():
    bridge = MockBridge()
    tid = bridge.create_midi_track("Keys")[0]
    same = MidiNote(pitch=60, start_beat=0.0, length_beats=1.0, velocity=100)
    # Inserts no longer double a note (same pitch, channel and tick), but a
    # session can still hold such pairs (pasted in Ardour), so set them up
    # with replace, which writes what it is given.
    bridge.replace_midi_notes(tid, [same, same, MidiNote(pitch=62, start_beat=1.0,
                                                          length_beats=1.0, velocity=100)], 0.0, None)
    assert len(bridge.get_midi_notes(tid)) == 3
    before = fingerprint(bridge, [tid])
    notes = bridge.get_midi_notes(tid)
    moved = [notes[0], notes[1], MidiNote(pitch=62, start_beat=1.5, length_beats=1.0, velocity=100)]
    bridge.replace_midi_notes(tid, moved, 0.0, None)
    d = diff(before, fingerprint(bridge, [tid]))
    assert any("1 of 3 notes changed in place" in c for c in d["details"]), d


# ----------------------------------------------------------------------
# (d) gain (and mute) under automation
# ----------------------------------------------------------------------

@requires_lua
@pytest.mark.parametrize("mode", ["Play", "Touch", "Latch"])
def test_gain_write_refused_while_the_fader_follows_automation(tmp_path, mode):
    steps, calls = run_script(tmp_path, [
        user("set_gain_automation", track="Chords", state=mode),
        call("ping"),
        call("set_track_gain", {"track_id": "Chords", "gain_db": -6.0}),
    ])
    before, failed = steps[1], steps[2]
    assert failed.error and f"follows its automation lane (mode: {mode})" in failed.error
    assert "set that lane to Manual" in failed.error
    assert failed.track("Chords")["gain"] == before.track("Chords")["gain"]
    assert failed.state["journal_depth"] == before.state["journal_depth"]
    assert not any(c.startswith("gain") and "set" in c for c in calls[-3:]), calls


@requires_lua
@pytest.mark.parametrize("mode", ["Off", "Write"])
def test_gain_write_still_works_when_the_lane_takes_values(tmp_path, mode):
    steps, _ = run_script(tmp_path, [
        user("set_gain_automation", track="Chords", state=mode),
        call("set_track_gain", {"track_id": "Chords", "gain_db": -6.0}),
        FLUSH,
        call("undo"),
    ])
    assert steps[1].error is None, steps[1].response
    assert steps[2].track("Chords")["gain"] == pytest.approx(0.501187, rel=1e-4)
    assert steps[3].track("Chords")["gain"] == pytest.approx(1.0)


@requires_lua
def test_without_the_guard_play_mode_was_a_silent_lie(tmp_path):
    """What the mock's Play mode models, shown directly: set_value is
    ignored. This is why the bridge must refuse rather than journal."""
    steps, calls = run_script(tmp_path, [
        user("set_gain_automation", track="Chords", state="Play"),
        call("set_track_gain", {"track_id": "Chords", "gain_db": -6.0}),
    ])
    assert steps[1].error
    assert steps[1].track("Chords")["gain"] == pytest.approx(1.0)
