"""A new note a few ticks from the same note already there replaces it.

Found live (2026-10-15, stock Ardour 8.12 and 9.8): a lo-fi beat at 75 bpm,
the drums swung and `humanize`d (starts drift up to 0.02 beats), looped to 8
bars, then "put a kick on the one of every bar". The new kicks sat on the grid
and the humanized ones 8 ticks later, so 5 of the 8 downbeats played two kicks
3 ms apart: a flam, louder than one kick, and the tool reported only the 3
exact matches. An existing note of the same pitch within 40 ticks (about 0.02
beats) of a new one is now the same hit and is replaced in the same undo step.
Notes written together in one call are never merged this way, so a flam
written on purpose stays.
"""
import pytest

from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.tools.core import registry

from .luaharness import call, requires_lua, run_script, user

BEAT = 24000
TICK = 1 / 1920


def note(pitch, start, length=0.2, velocity=100, channel=9):
    return {"pitch": pitch, "start_beat": start, "length_beats": length,
            "velocity": velocity, "channel": channel}


def starts(step, pitch):
    return sorted(round(n["start_beat"], 5) for n in step.result["notes"] if n["pitch"] == pitch)


# kicks a humanize pass left 8 ticks late (and one 8 ticks early), snares on 2 and 4
HUMANIZED = [note(36, 0.0 + 8 * TICK), note(36, 4.0 - 8 * TICK),
             note(38, 1.0), note(38, 3.0), note(38, 5.0), note(38, 7.0)]
SETUP = [
    user("draw_region", track="Drums", samples=8 * BEAT),
    call("insert_midi_notes", {"track_id": "Drums", "notes": HUMANIZED}),
]


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_kicks_on_the_grid_replace_humanized_kicks_instead_of_flamming(tmp_path, ardour):
    steps, _ = run_script(tmp_path, SETUP + [
        call("insert_midi_notes", {"track_id": "Drums",
                                   "notes": [note(36, 0.0), note(36, 4.0)]}),
        call("get_midi_notes", {"track_id": "Drums"}),
        call("undo"),
        call("get_midi_notes", {"track_id": "Drums"}),
    ], ardour=ardour)
    ins, got, undo, back = steps[2:]
    assert ins.error is None, ins.response
    assert ins.result["replaced_near_onset"] == 2
    assert ins.result["replaced_same_onset"] == 0
    # before the fix: [0.0, 0.00417, 3.99583, 4.0]
    assert starts(got, 36) == [0.0, 4.0]
    assert starts(got, 38) == [1.0, 3.0, 5.0, 7.0]
    assert undo.error is None, undo.response
    assert starts(back, 36) == [round(8 * TICK, 5), round(4.0 - 8 * TICK, 5)]


@requires_lua
def test_the_window_is_about_two_hundredths_of_a_beat(tmp_path):
    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Drums", samples=8 * BEAT),
        call("insert_midi_notes", {"track_id": "Drums", "notes": [
            note(38, 1.0 + 40 * TICK),       # at the edge: same hit
            note(38, 3.0 + 41 * TICK),       # just past it: another note
            note(38, 5.0 + 0.0625)]}),       # a 64th late: another note
        call("insert_midi_notes", {"track_id": "Drums", "notes": [
            note(38, 1.0), note(38, 3.0), note(38, 5.0)]}),
        call("get_midi_notes", {"track_id": "Drums"}),
    ], ardour="9")
    ins, got = steps[2], steps[3]
    assert ins.result["replaced_near_onset"] == 1
    assert starts(got, 38) == [1.0, 3.0, round(3.0 + 41 * TICK, 5), 5.0, 5.0625]


@requires_lua
def test_a_flam_written_in_one_call_keeps_both_strokes(tmp_path):
    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Drums", samples=4 * BEAT),
        call("insert_midi_notes", {"track_id": "Drums", "notes": [
            note(38, 1.0 - 28 * TICK, velocity=60), note(38, 1.0)]}),
        call("get_midi_notes", {"track_id": "Drums"}),
    ], ardour="9")
    ins, got = steps[1], steps[2]
    assert ins.result["replaced_near_onset"] == 0
    assert ins.result["duplicates_in_call"] == 0
    assert starts(got, 38) == [round(1.0 - 28 * TICK, 5), 1.0]


@requires_lua
def test_another_pitch_nearby_is_left_alone(tmp_path):
    steps, _ = run_script(tmp_path, SETUP + [
        call("insert_midi_notes", {"track_id": "Drums", "notes": [note(35, 0.0)]}),
        call("get_midi_notes", {"track_id": "Drums"}),
    ], ardour="9")
    assert steps[2].result["replaced_near_onset"] == 0
    assert starts(steps[3], 36) == [round(8 * TICK, 5), round(4.0 - 8 * TICK, 5)]
    assert starts(steps[3], 35) == [0.0]


# ---------------------------------------------------------------- the tools

def test_humanize_then_kicks_on_the_one_does_not_stack_on_the_mock():
    ctx = ToolContext(bridge=MockBridge())
    registry.execute("set_tempo", {"bpm": 75}, ctx)
    tid = registry.execute("create_midi_track",
                           {"name": "Drums", "instrument_id": "gm:drums"}, ctx)["track_id"]
    registry.execute("insert_drum_pattern", {"track_id": tid, "style": "hip_hop", "bars": 2}, ctx)
    registry.execute("humanize", {"track_id": tid, "timing_beats": 0.02, "velocity": 0,
                                  "seed": 7}, ctx)
    registry.execute("duplicate_region", {"track_id": tid, "region_index": 0, "times": 3}, ctx)
    r = registry.execute("insert_midi_notes", {"track_id": tid, "notes": [
        {"pitch": 36, "start_beat": 4.0 * b, "length_beats": 0.2, "velocity": 100}
        for b in range(8)]}, ctx)
    assert r["replaced_near_onset"] >= 1
    assert r["replaced_existing"] >= r["replaced_near_onset"]
    assert "flam" in r["note"]
    kicks = sorted(n.start_beat for n in ctx.bridge.get_midi_notes(tid) if n.pitch == 36)
    gaps = [b - a for a, b in zip(kicks, kicks[1:])]
    assert min(gaps) > 0.02 + 1e-9, kicks
