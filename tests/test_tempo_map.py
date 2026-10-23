"""Tempo changes: notes, regions and curves stay on their beats.

The bridge used to turn beats into samples at the tempo of the session start.
That is right only before the first tempo change, so on a song that slows
down at bar 3 a region grown past it got the wrong length (or the grow was
refused), and an audio region moved to bar 4 landed somewhere else. And on
Ardour 9.8 a curve written before "set the tempo to 90" kept its samples and
slid off its bars (LIVE_ARDOUR.md, 2026-10-04); on 8.12 Ardour moved it, and
Stem's undo of that curve then refused.

These run the real bridge_impl.lua under tests/lua/mock_ardour.lua with a
tempo map: 120 bpm from beat 0, 60 bpm from beat 8, 48 kHz. So a beat is
24000 samples before beat 8 and 48000 after it; beat 8 is sample 192000.
"""
import pytest

from stem.agent.loop import ToolContext
from stem.tools.core import registry

from .luaharness import call, requires_lua, run_script, user
from .test_ardour_bridge_replace import RecordingBridge

BEAT = 24000
SLOW = [(8, 60)]


def at(beat):
    """the sample the test map puts a beat on"""
    if beat <= 8:
        return int(beat * BEAT)
    return 8 * BEAT + int((beat - 8) * 2 * BEAT)


def note(pitch, start, length=1.0):
    return {"pitch": pitch, "start_beat": start, "length_beats": length,
            "velocity": 100, "channel": 0}


def clean(step):
    h = step.state["history"]
    return h["open"] == "" and h["warnings"] == []


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_a_region_grows_past_a_tempo_change_to_the_bar_asked_for(tmp_path, ardour):
    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Chords", samples=4 * BEAT),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(60, 12.0)]}),
        call("get_midi_notes", {"track_id": "Chords"}),
        call("undo", {}),
    ], ardour=ardour, tempo_changes=SLOW)
    ins, read, undo = steps[1], steps[2], steps[3]
    assert ins.error is None, ins.response
    region = ins.state["routes"][0]["regions"][0]
    # bars of 4 beats: 16 beats, which ends at sample 8*24000 + 8*48000
    assert region["length_ticks"] == 16 * 1920
    assert region["length"] == at(16)
    got = [(n["pitch"], n["start_beat"]) for n in read.result["notes"]]
    assert got == [(60, 12.0)]
    assert undo.result["undone"] is True, undo.response
    assert undo.state["routes"][0]["regions"][0]["length_ticks"] == 4 * 1920
    assert clean(undo)


@requires_lua
def test_an_audio_region_moves_to_the_sample_the_tempo_map_gives_its_beat(tmp_path):
    steps, _ = run_script(tmp_path, [
        user("add_audio_track", name="Loop"),
        user("add_audio_region", track="Loop", position_samples=0, length_samples=4 * BEAT),
        call("move_region", {"track_id": "Loop", "region_index": 0, "to_beat": 12.0}),
        call("get_regions", {"track_id": "Loop"}),
    ], tempo_changes=SLOW)
    mv, lst = steps[2], steps[3]
    assert mv.error is None, mv.response
    loop = [r for r in mv.state["routes"] if r["name"] == "Loop"][0]
    # beat 12 is 8 beats at 120 and 4 at 60: 192000 + 192000
    assert loop["regions"][0]["pos_samples"] == at(12) == 384000
    assert lst.result["regions"][0]["position_beat"] == pytest.approx(12.0)
    assert mv.result["to_beat"] == pytest.approx(12.0)


@requires_lua
def test_audio_copies_go_end_to_end_in_time_across_a_tempo_change(tmp_path):
    """A 2-second loop at beat 4 is 4 beats at 120 and 2 beats at 60. Its
    copies sit end to end in samples; spaced by 4 beats they would leave a
    2-beat gap after the change."""
    steps, _ = run_script(tmp_path, [
        user("add_audio_track", name="Loop"),
        user("add_audio_region", track="Loop", position_samples=4 * BEAT, length_samples=4 * BEAT),
        call("duplicate_region", {"track_id": "Loop", "region_index": 0, "times": 2}),
    ], tempo_changes=SLOW)
    dup = steps[2]
    assert dup.error is None, dup.response
    loop = [r for r in dup.state["routes"] if r["name"] == "Loop"][0]
    assert sorted(r["pos_samples"] for r in loop["regions"]) == [96000, 192000, 288000]
    assert dup.result["copy_start_beats"] == pytest.approx([8.0, 10.0])
    assert dup.result["end_beat"] == pytest.approx(12.0)
    assert clean(dup)


@requires_lua
def test_midi_copies_still_go_a_region_length_in_beats_apart(tmp_path):
    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Chords", samples=4 * BEAT),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(60, 0.0)]}),
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 3}),
        call("get_regions", {"track_id": "Chords"}),
    ], tempo_changes=SLOW)
    dup, lst = steps[2], steps[3]
    assert dup.error is None, dup.response
    assert dup.result["copy_start_beats"] == [4.0, 8.0, 12.0]
    assert [r["position_samples"] for r in lst.result["regions"]] == [0, at(4), at(8), at(12)]


FADE = call("write_automation", {"track_id": "Chords", "parameter": "gain",
                                 "points": [{"beat": 0, "value": -40}, {"beat": 16, "value": 0}]})


def lane_samples(step, track="Chords", lane="gain_auto"):
    r = [x for x in step.state["routes"] if x["name"] == track][0]
    return [p["s"] for p in r[lane]["points"]]


@requires_lua
def test_set_tempo_keeps_a_curve_on_its_beats_where_ardour_leaves_it(tmp_path):
    """9.8 live: the points kept their samples, so the fade over bars 1-4
    ended on beat 8 at 60 bpm. Stem now puts them back on their beats."""
    steps, _ = run_script(tmp_path, [
        FADE,
        call("set_tempo", {"bpm": 60}),
        call("get_automation", {"track_id": "Chords"}),
        call("undo", {}),
    ], ardour="9")
    fade, tempo, read, undo = steps
    assert lane_samples(fade) == [0, 16 * BEAT]
    assert tempo.error is None, tempo.response
    assert lane_samples(tempo) == [0, 16 * 2 * BEAT]
    assert tempo.result["automation_kept_on_beat"] == [
        {"track": "Chords", "parameter": "gain", "points": 2}]
    assert tempo.result["automation_followed_by_ardour"] == 0
    assert [p["beat"] for p in read.result["gain"]["points"]] == [0, 16]
    # undoing the tempo puts the curve back on the same beats at 120
    assert undo.result["undone"] is True, undo.response
    assert lane_samples(undo) == [0, 16 * BEAT]
    assert undo.state["tempo"] == 120


@requires_lua
def test_set_tempo_leaves_a_curve_ardour_already_moved(tmp_path):
    """8.12 live: Ardour moved the points itself. Stem must not move them twice."""
    steps, _ = run_script(tmp_path, [
        FADE,
        call("set_tempo", {"bpm": 60}),
    ], ardour="8", lanes_follow_tempo=True)
    tempo = steps[1]
    assert tempo.error is None, tempo.response
    assert lane_samples(tempo) == [0, 16 * 2 * BEAT]
    assert tempo.result["automation_kept_on_beat"] == []
    assert tempo.result["automation_followed_by_ardour"] == 1


@requires_lua
def test_set_tempo_leaves_alone_a_lane_that_changed_some_other_way(tmp_path):
    """Only a lane that is exactly where it was is put back on its beats."""
    steps, _ = run_script(tmp_path, [
        FADE,
        call("set_tempo", {"bpm": 60}),
    ], ardour="9")
    assert steps[1].result["automation_kept_on_beat"] != []   # control: it does move
    # nothing else written: an empty lane is never touched
    steps, _ = run_script(tmp_path, [call("set_tempo", {"bpm": 60})], ardour="9")
    assert steps[0].result["automation_kept_on_beat"] == []
    assert lane_samples(steps[0]) == []


@requires_lua
@pytest.mark.parametrize("follow", [True, False])
def test_undo_of_a_curve_after_the_user_changed_the_tempo(tmp_path, follow):
    """8.12 live: Ardour moved Stem's points with the tempo, and Stem's undo
    of the curve refused because the samples no longer matched. The points
    are still exactly Stem's curve in beats, so the undo goes ahead, and the
    user's own point comes back on its beat."""
    steps, _ = run_script(tmp_path, [
        user("draw_automation", track="Chords", parameter="gain", samples=20 * BEAT, value=0.5),
        FADE,
        user("set_tempo", bpm=60),
        call("undo", {}),
    ], ardour="8" if follow else "9", lanes_follow_tempo=follow)
    undo = steps[3]
    assert undo.result["undone"] is True, undo.response
    # the user's point at beat 20: 20 * 48000 at 60 bpm when Ardour moved it,
    # its old sample when Ardour left it
    assert lane_samples(undo) == [20 * 2 * BEAT if follow else 20 * BEAT]


@requires_lua
def test_undo_of_a_curve_still_refuses_after_a_user_edit(tmp_path):
    steps, _ = run_script(tmp_path, [
        FADE,
        user("set_tempo", bpm=60),
        user("draw_automation", track="Chords", parameter="gain", samples=4 * BEAT, value=0.5),
        call("undo", {}),
    ], ardour="8", lanes_follow_tempo=True)
    undo = steps[3]
    assert undo.result["undone"] is False
    assert "edited since" in undo.result["error"]


@requires_lua
def test_set_tempo_reports_audio_regions_that_keep_their_time(tmp_path):
    steps, _ = run_script(tmp_path, [
        user("add_audio_track", name="Loop"),
        user("add_audio_region", track="Loop", position_samples=4 * BEAT, length_samples=4 * BEAT),
        call("set_tempo", {"bpm": 60}),
        call("undo", {}),
    ])
    tempo, undo = steps[2], steps[3]
    assert tempo.error is None, tempo.response
    off = tempo.result["audio_regions_off_beat"]
    assert len(off) == 1 and off[0]["track"] == "Loop"
    assert off[0]["was_beat"] == pytest.approx(4.0) and off[0]["now_beat"] == pytest.approx(2.0)
    # Stem does not move it: it keeps its time, as Ardour keeps it
    loop = [r for r in tempo.state["routes"] if r["name"] == "Loop"][0]
    assert loop["regions"][0]["pos_samples"] == 4 * BEAT
    assert undo.result["undone"] is True


@requires_lua
def test_one_tempo_still_gives_the_same_samples(tmp_path):
    """No tempo change: the tempo map and the old formula agree."""
    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Chords", samples=4 * BEAT),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(60, 9.0)]}),
    ])
    region = steps[1].state["routes"][0]["regions"][0]
    assert region["length"] == 12 * BEAT and region["length_ticks"] == 12 * 1920


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_a_resize_that_lands_wrong_is_taken_back(tmp_path, ardour):
    """Live 2026-10-07 (old bridge, past a tempo change): "Ardour did not
    resize the MIDI region", and the region was left grown to 16 beats with
    no note in it. A failed check now undoes the change it was checking."""
    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Chords", samples=4 * BEAT),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(60, 9.0)]}),
    ], ardour=ardour, resize_wrong=True)
    ins = steps[1]
    assert ins.error and "did not resize" in ins.error, ins.response
    region = ins.state["routes"][0]["regions"][0]
    assert region["length_ticks"] == 4 * 1920
    assert region["notes"] == []
    assert clean(ins)
    assert ins.state["journal_depth"] == 0


@requires_lua
def test_a_move_that_lands_wrong_is_taken_back(tmp_path):
    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Chords", samples=4 * BEAT),
        call("move_region", {"track_id": "Chords", "region_index": 0, "to_beat": 8.0}),
    ], move_wrong=True)
    mv = steps[1]
    assert mv.error and "did not move" in mv.error, mv.response
    assert mv.state["routes"][0]["regions"][0]["pos"] == 0
    assert clean(mv)


def test_the_set_tempo_tool_passes_on_what_moved_and_what_did_not():
    answer = {"ok": True, "action_id": "stem-3", "bpm": 90,
              "automation_kept_on_beat": [{"track": "Pad", "parameter": "gain", "points": 2}],
              "automation_followed_by_ardour": 0,
              "audio_regions_off_beat": [{"track": "Loop", "region_id": "377",
                                          "was_beat": 4, "now_beat": 3}]}
    ctx = ToolContext(bridge=RecordingBridge({"set_tempo": answer}))
    out = registry.execute("set_tempo", {"bpm": 90}, ctx)
    assert out["action_id"] == "stem-3"
    assert out["curves_kept_on_beat"] == ["gain on Pad"]
    assert out["audio_regions_off_beat"][0]["now_beat"] == 3
    assert "seconds" in out["audio_note"]


def test_the_set_tempo_tool_stays_quiet_when_nothing_moved():
    # an empty Lua table arrives as {}
    answer = {"ok": True, "action_id": "stem-1", "automation_kept_on_beat": {},
              "audio_regions_off_beat": {}}
    ctx = ToolContext(bridge=RecordingBridge({"set_tempo": answer}))
    out = registry.execute("set_tempo", {"bpm": 100}, ctx)
    assert out["action_id"] == "stem-1" and out["bpm"] == 100
    for key in ("curves_kept_on_beat", "audio_regions_off_beat", "audio_note"):
        assert key not in out



# ---- markers keep their beat (2026-10-23) ----
# Live on 8.12 and 9.8 every Location is audio time: a 122 -> 100 bpm change
# left a marker placed at beat 16 on beat 13.1. set_tempo now moves Stem's
# markers back onto their beats, and add_marker takes a beat (or a bar) so
# nothing converts seconds at a stale tempo.

@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_set_tempo_keeps_markers_on_their_beats_and_undo_puts_them_back(tmp_path, ardour):
    steps, _ = run_script(tmp_path, [
        call("add_marker", {"name": "Drop", "position_beats": 16}),
        call("add_marker", {"name": "Intro", "position_seconds": 0}),
        call("set_tempo", {"bpm": 60}),
        call("undo", {}),
    ], ardour=ardour)
    drop, intro, tempo, undo = steps
    assert drop.error is None, drop.response
    assert drop.result["beat"] == 16 and drop.result["position"] == 8.0
    assert [(m["name"], m["pos"]) for m in drop.state["markers"]] == [("Drop", 16 * BEAT)]
    assert tempo.error is None, tempo.response
    assert tempo.result["markers_kept_on_beat"] == 1          # Intro at 0 never moves
    assert ("Drop", 16 * 2 * BEAT) in [(m["name"], m["pos"]) for m in tempo.state["markers"]]
    assert undo.result["undone"] is True
    assert ("Drop", 16 * BEAT) in [(m["name"], m["pos"]) for m in undo.state["markers"]]


@requires_lua
def test_add_marker_by_beat_goes_through_the_tempo_map(tmp_path):
    # 120 bpm to beat 8, 60 after: beat 12 is 4 s + 4 s, not 6 s
    steps, _ = run_script(tmp_path, [
        call("add_marker", {"name": "Chorus", "position_beats": 12}),
    ], ardour="9", tempo_changes=SLOW)
    (m,) = steps
    assert m.error is None, m.response
    assert m.result["position"] == at(12) / 48000 == 8.0
    assert m.state["markers"][0]["pos"] == at(12)


@requires_lua
def test_undo_twice_after_set_tempo_removes_the_marker(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("add_marker", {"name": "Drop", "position_beats": 16}),
        call("set_tempo", {"bpm": 60}),
        call("undo", {}),
        call("undo", {}),
    ], ardour="9")
    assert steps[2].result["undone"] is True and steps[3].result["undone"] is True, steps[3].response
    assert steps[3].state["markers"] == []
