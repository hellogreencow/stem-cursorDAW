"""Swing and humanize keep a loop on the bar grid (live 8.12 and 9.8, 2026-10-15).

A lo-fi beat at 75 bpm: the hip_hop pattern for 2 bars, then `quantize` with
swing 0.33 on the 16ths, then `duplicate_region` to fill 8 bars. Swing moved
the last 16th hat to beat 7.8325; its 0.2-beat tail ended at 8.0325, so the
region grew a whole bar (8 -> 12 beats) and the copies landed on 12, 24 and 36:
a silent bar after every loop, and the drums a bar further behind the chords
with each copy. Now a tail that pokes past its region's end by less than a
16th note is trimmed to end there and the region keeps its length. A note that
starts past the end, or a tail held well into the next bar, still grows it.

Run against the real bridge_impl.lua under tests/lua/mock_ardour.lua (120 bpm,
48 kHz: one beat = 24000 samples), and through the tools on MockBridge.
"""
import pytest

from stem.agent.loop import ToolContext
from stem.bridge.base import MidiNote
from stem.bridge.mock import MockBridge
from stem.tools.core import registry

from .luaharness import call, requires_lua, run_script

BEAT = 24000


def note(pitch, start, length=0.2, velocity=100):
    return {"pitch": pitch, "start_beat": start, "length_beats": length,
            "velocity": velocity, "channel": 9}


def hats(bars=2):
    """16th hats, 0.2 beats long, like insert_drum_pattern's hip_hop."""
    return [note(42, i * 0.25, velocity=100 if i % 2 == 0 else 70)
            for i in range(bars * 16)]


def swung(ns, swing=0.33, grid=0.25):
    out = []
    for n in ns:
        slot = round(n["start_beat"] / grid)
        start = slot * grid + (swing * grid if slot % 2 else 0.0)
        out.append(dict(n, start_beat=round(start, 6)))
    return out


def regions_of(step, track):
    return [(r["pos"], r["length"]) for r in step.track(track)["regions"]]


def last_tail(step, track):
    """end (in beats from the region start) of the latest-ending note in the
    first region"""
    r = step.track(track)["regions"][0]
    return max(n["end_beat"] if "end_beat" in n else n["start_beat"] + n["length_beats"]
               for n in r["notes"])


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_swing_on_a_two_bar_loop_keeps_the_region_and_copies_on_the_bars(tmp_path, ardour):
    straight = hats()
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Drums", "notes": straight}),
        call("replace_midi_notes", {"track_id": "Drums", "notes": swung(straight),
                                    "start_beat": 0.0}),
        call("duplicate_region", {"track_id": "Drums", "region_index": 0, "times": 3}),
    ], ardour=ardour)
    made, swing, dup = steps
    assert made.error is None and swing.error is None, (made.response, swing.response)
    assert regions_of(made, "Drums") == [(0, 8 * BEAT)]
    # before the fix: (0, 12 * BEAT) and copies on 12, 24, 36
    assert regions_of(swing, "Drums") == [(0, 8 * BEAT)]
    assert swing.result["tails_trimmed"] == 1
    assert dup.error is None, dup.response
    assert dup.result["copy_start_beats"] == [8, 16, 24]


@requires_lua
def test_the_trimmed_note_ends_on_the_region_end_and_undo_restores_it(tmp_path):
    straight = hats()
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Drums", "notes": straight}),
        call("replace_midi_notes", {"track_id": "Drums", "notes": swung(straight),
                                    "start_beat": 0.0}),
        call("get_midi_notes", {"track_id": "Drums"}),
        call("undo", {}),
        call("get_midi_notes", {"track_id": "Drums"}),
    ], ardour="9")
    _, _, after, undo, back = steps
    last = max(after.result["notes"], key=lambda n: n["start_beat"])
    assert last["start_beat"] == pytest.approx(7.8325, abs=1e-3)
    assert last["start_beat"] + last["length_beats"] == pytest.approx(8.0, abs=1e-3)
    others = [n for n in after.result["notes"] if n is not last]
    assert all(n["length_beats"] == pytest.approx(0.2, abs=1e-3) for n in others)
    assert undo.error is None, undo.response
    assert sorted((round(n["start_beat"], 3), round(n["length_beats"], 3))
                  for n in back.result["notes"]) == \
        sorted((n["start_beat"], n["length_beats"]) for n in straight)


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_a_swung_part_written_on_an_empty_track_makes_two_bars_not_three(tmp_path, ardour):
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Drums", "notes": swung(hats())}),
    ], ardour=ardour)
    assert steps[0].error is None, steps[0].response
    assert regions_of(steps[0], "Drums") == [(0, 8 * BEAT)]
    assert steps[0].result["tails_trimmed"] == 1


@requires_lua
def test_a_tail_held_into_the_next_bar_still_grows_the_region(tmp_path):
    """Half a beat over the bar line is a held note, not a nudge."""
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(60, 0.0, 4.0)]}),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(64, 2.0, 2.5)]}),
    ], ardour="9")
    assert regions_of(steps[0], "Chords") == [(0, 4 * BEAT)]
    assert regions_of(steps[1], "Chords") == [(0, 8 * BEAT)]
    assert steps[1].result["tails_trimmed"] == 0


@requires_lua
def test_a_note_starting_past_the_end_still_grows_the_region(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(60, 0.0, 4.0)]}),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(64, 4.0, 0.1)]}),
    ], ardour="9")
    assert regions_of(steps[1], "Chords") == [(0, 8 * BEAT)]


@requires_lua
def test_swing_after_looping_keeps_tails_out_of_the_next_copy(tmp_path):
    """Swing over all 8 bars of a looped part: each copy's last hat is trimmed
    at the copy's end instead of running into the next copy."""
    straight = hats()
    looped = [dict(n, start_beat=n["start_beat"] + 8 * k) for k in range(4) for n in straight]
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Drums", "notes": straight}),
        call("duplicate_region", {"track_id": "Drums", "region_index": 0, "times": 3}),
        call("replace_midi_notes", {"track_id": "Drums", "notes": swung(looped),
                                    "start_beat": 0.0}),
    ], ardour="9")
    swing = steps[-1]
    assert swing.error is None, swing.response
    assert [length for _, length in regions_of(swing, "Drums")] == [8 * BEAT] * 4
    # the last copy's tail too: it ends on 32, it does not grow a ninth bar
    assert swing.result["tails_trimmed"] == 4


@requires_lua
def test_unchanged_notes_written_back_are_never_trimmed(tmp_path):
    """The edit tools send untouched notes back with the changed ones; a
    replace that only moves the first hat must not touch the last one."""
    straight = hats()
    moved = [dict(straight[0], velocity=90)] + straight[1:]
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Drums", "notes": straight}),
        call("replace_midi_notes", {"track_id": "Drums", "notes": moved, "start_beat": 0.0}),
    ], ardour="9")
    assert steps[1].error is None, steps[1].response
    assert steps[1].result["tails_trimmed"] == 0
    assert steps[1].result["unchanged"] == len(straight) - 1


# ---------------------------------------------------------------- the tools

def lofi_ctx():
    ctx = ToolContext(bridge=MockBridge())
    registry.execute("set_tempo", {"bpm": 75}, ctx)
    tid = registry.execute("create_midi_track",
                           {"name": "Drums", "instrument_id": "gm:drums"}, ctx)["track_id"]
    r = registry.execute("insert_drum_pattern",
                         {"track_id": tid, "style": "hip_hop", "bars": 2}, ctx)
    assert "error" not in r, r
    return ctx, tid


def test_quantize_with_swing_then_loop_lands_copies_on_the_bars():
    ctx, tid = lofi_ctx()
    q = registry.execute("quantize", {"track_id": tid, "grid": 0.25, "swing": 0.33}, ctx)
    assert q["tails_trimmed"] == 1 and "16th" in q["tail_note"]
    d = registry.execute("duplicate_region", {"track_id": tid, "region_index": 0, "times": 3}, ctx)
    assert d["copy_start_beats"] == [8.0, 16.0, 24.0]


def test_humanize_then_loop_lands_copies_on_the_bars():
    ctx, tid = lofi_ctx()
    registry.execute("quantize", {"track_id": tid, "grid": 0.25, "swing": 0.33}, ctx)
    registry.execute("humanize", {"track_id": tid, "timing_beats": 0.02, "velocity": 8,
                                  "seed": 7}, ctx)
    d = registry.execute("duplicate_region", {"track_id": tid, "region_index": 0, "times": 3}, ctx)
    assert d["copy_start_beats"] == [8.0, 16.0, 24.0]
    assert d["end_beat"] == 32.0


def test_no_trim_no_tail_fields():
    ctx, tid = lofi_ctx()
    q = registry.execute("quantize", {"track_id": tid, "grid": 0.5, "strength": 1.0,
                                      "start_beat": 0, "end_beat": 4}, ctx)
    assert "tails_trimmed" not in q


def test_mock_trims_only_what_was_written():
    b = MockBridge()
    t = b.create_midi_track("Drums")[0]
    b.insert_midi_notes(t, [MidiNote(42, 0.0, 4.0, 100, 0)])          # one bar
    b.insert_midi_notes(t, [MidiNote(42, 3.9, 0.2, 100, 0)])
    assert b.last_insert["tails_trimmed"] == 1
    assert sorted((n.start_beat, round(n.length_beats, 6)) for n in b.get_midi_notes(t)) == \
        [(0.0, 4.0), (3.9, 0.1)]
    assert b.get_regions(t)[0]["length_beats"] == 4.0
