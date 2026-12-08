"""A note written on top of an identical one replaces it instead of doubling it.

Found live (2026-10-13, stock Ardour 8.12 and 9.8): a trap beat, then "make
the drums busier" as 16th hi-hats over all 8 bars. 80 of the 128 new hats
landed on hats the pattern already had (same pitch and tick; the pattern's on
channel 9, the new ones on 0, which the kit plays alike), and Ardour kept both. On the AVL kit each doubled hit exported 6-7 dB louder than
a single hit of the same velocity, so the busier hats came out as stray
accents. Inserts now drop the old note where a new one lands on it, in the
same note diff (one undo puts it back), and the tools say how many.
"""
import pytest

from stem.agent.loop import ToolContext
from stem.bridge.base import MidiNote
from stem.bridge.mock import MockBridge
from stem.tools.core import registry

from .luaharness import call, requires_lua, run_script, user

BEAT = 24000  # 120 bpm, 48 kHz


def note(pitch, start, length=0.25, velocity=100, channel=0):
    return {"pitch": pitch, "start_beat": start, "length_beats": length,
            "velocity": velocity, "channel": channel}


def rows(step):
    return sorted((round(n["start_beat"], 6), n["pitch"], n["velocity"], n.get("channel", 0))
                  for n in step.result["notes"])


# A one-bar pattern (hats on the 8ths, channel 9 as the drum tools write them)
# copied to 4 bars, like a duplicated loop.
PATTERN = [note(36, 0.0, channel=9), note(38, 2.0, channel=9)] + \
    [note(42, b * 0.5, velocity=90, channel=9) for b in range(8)]
SETUP = [
    user("draw_region", track="Drums", samples=4 * BEAT),
    call("insert_midi_notes", {"track_id": "Drums", "notes": PATTERN}),
    call("duplicate_region", {"track_id": "Drums", "region_index": 0, "times": 3}),
]
HATS_16 = [note(42, i * 0.25, length=0.125, velocity=70) for i in range(64)]


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_busier_hats_over_a_copied_loop_replace_instead_of_doubling(tmp_path, ardour):
    steps, _ = run_script(tmp_path, SETUP + [
        call("get_midi_notes", {"track_id": "Drums"}),
        call("insert_midi_notes", {"track_id": "Drums", "notes": HATS_16}),
        call("get_midi_notes", {"track_id": "Drums"}),
        call("undo"),
        call("get_midi_notes", {"track_id": "Drums"}),
    ], ardour=ardour)
    before, ins, after, undo, back = steps[3], steps[4], steps[5], steps[6], steps[7]
    assert len(before.result["notes"]) == 40
    assert ins.error is None, ins.response
    assert ins.result["inserted"] == 64
    assert ins.result["replaced_same_onset"] == 32       # the 8th-note hats, 8 per bar
    assert ins.result["regions_written"] == 4
    got = rows(after)
    assert len(got) == 40 - 32 + 64
    onsets = [(s, p, ch) for (s, p, _v, ch) in got]
    assert len(onsets) == len(set(onsets)), "a note is sounded twice"
    # the new hit wins: every hat is now at the new velocity
    assert {v for (_s, p, v, _c) in got if p == 42} == {70}
    # kick and snare untouched in every copy
    assert [(s, p) for (s, p, _v, _c) in got if p != 42] == \
        [(b + o, p) for b in (0.0, 4.0, 8.0, 12.0) for (o, p) in ((0.0, 36), (2.0, 38))]
    assert undo.error is None, undo.response
    assert rows(back) == rows(before)


@requires_lua
def test_another_channel_still_counts_as_the_same_hit(tmp_path):
    """The live case: pattern hats on channel 9 (the drum tools' channel),
    the agent's extra hats on channel 0 (insert_midi_notes' default). The
    kit plays both, so it is the same hit; the new note keeps its channel."""
    steps, _ = run_script(tmp_path, SETUP + [
        call("insert_midi_notes", {"track_id": "Drums", "notes": [note(42, 0.5, velocity=60, channel=9)]}),
        call("get_midi_notes", {"track_id": "Drums"}),
    ])
    ins, got = steps[3], steps[4]
    assert ins.error is None, ins.response
    assert ins.result["replaced_same_onset"] == 1
    assert [(s, v, ch) for (s, p, v, ch) in rows(got) if p == 42 and s == 0.5] == [(0.5, 60, 9)]
    assert len(got.result["notes"]) == 40


@requires_lua
def test_same_pitch_on_another_tick_or_another_pitch_is_left_alone(tmp_path):
    # (a hundredth of a beat late is now the same hit: see
    # test_near_onsets.py; a 64th note late is still another note)
    steps, _ = run_script(tmp_path, SETUP + [
        call("insert_midi_notes", {"track_id": "Drums", "notes": [
            note(42, 0.5625),               # a 64th note late
            note(46, 0.5)]}),               # other pitch
        call("get_midi_notes", {"track_id": "Drums"}),
    ])
    ins, got = steps[3], steps[4]
    assert ins.error is None, ins.response
    assert ins.result["replaced_same_onset"] == 0
    assert ins.result["replaced_near_onset"] == 0
    assert len(got.result["notes"]) == 42


@requires_lua
def test_repeats_inside_one_call_are_written_once(tmp_path):
    steps, _ = run_script(tmp_path, [
        user("draw_region", track="Chords", samples=4 * BEAT),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [
            note(60, 1.0, velocity=50), note(60, 1.0, velocity=80), note(64, 1.0)]}),
        call("get_midi_notes", {"track_id": "Chords"}),
    ])
    ins, got = steps[1], steps[2]
    assert ins.error is None, ins.response
    assert ins.result["duplicates_in_call"] == 1 and ins.result["inserted"] == 2
    assert rows(got) == [(1.0, 60, 80, 0), (1.0, 64, 100, 0)]


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_first_insert_on_an_empty_track_still_collapses_repeats(tmp_path, ardour):
    """No region yet (8.x bounces one, 9.x draws one): nothing to replace,
    but repeats inside the call are still written once."""
    steps, _ = run_script(tmp_path, [
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(60, 0.0), note(60, 0.0)]}),
        call("get_midi_notes", {"track_id": "Chords"}),
    ], ardour=ardour)
    assert steps[0].error is None, steps[0].response
    assert steps[0].result["duplicates_in_call"] == 1
    assert steps[0].result["replaced_same_onset"] == 0
    assert len(steps[1].result["notes"]) == 1


# ---- the tools (Python mock) ----

def _ctx():
    return ToolContext(bridge=MockBridge())


def test_a_second_pattern_on_top_reports_replaced_notes_and_undo_restores():
    ctx = _ctx()
    t = registry.execute("create_midi_track", {"name": "Drums"}, ctx)["track_id"]
    first = registry.execute("insert_drum_pattern", {"track_id": t, "style": "trap", "bars": 2}, ctx)
    n1 = len(ctx.bridge.get_midi_notes(t))
    assert "replaced_existing" not in first
    again = registry.execute("insert_drum_pattern", {"track_id": t, "style": "trap", "bars": 2}, ctx)
    assert again["replaced_existing"] == n1
    assert "louder" in again["note"]
    assert len(ctx.bridge.get_midi_notes(t)) == n1
    assert again["verified"]["checked"] is True
    registry.execute("undo", {}, ctx)
    assert len(ctx.bridge.get_midi_notes(t)) == n1


def test_insert_midi_notes_tool_reports_the_replacements():
    ctx = _ctx()
    t = registry.execute("create_midi_track", {"name": "Drums"}, ctx)["track_id"]
    registry.execute("insert_midi_notes", {"track_id": t, "notes": [
        {"pitch": 42, "start_beat": b * 0.5, "length_beats": 0.25} for b in range(8)]}, ctx)
    r = registry.execute("insert_midi_notes", {"track_id": t, "notes": [
        {"pitch": 42, "start_beat": b * 0.25, "length_beats": 0.125, "velocity": 70}
        for b in range(16)]}, ctx)
    assert r["inserted"] == 16 and r["replaced_existing"] == 8
    assert r["track_note_count"] == 16
    assert "Drums" in " ".join(r["verified"]["changes"]) or r["verified"]["changed"]


def test_plain_inserts_carry_no_replacement_fields():
    ctx = _ctx()
    t = registry.execute("create_midi_track", {"name": "Keys"}, ctx)["track_id"]
    r = registry.execute("insert_chord_progression",
                         {"track_id": t, "key": "F", "progression": "vi_IV_I_V"}, ctx)
    assert "replaced_existing" not in r and "note" not in r


def test_mock_bridge_rule_matches_the_lua_rule():
    b = MockBridge()
    t = b.create_midi_track("Drums")[0]
    b.insert_midi_notes(t, [MidiNote(pitch=42, start_beat=0.5, length_beats=0.2, velocity=90)])
    b.insert_midi_notes(t, [MidiNote(pitch=42, start_beat=0.0, length_beats=0.2, velocity=70)],
                        start_beat=0.5)
    assert [(n.start_beat, n.velocity) for n in b.get_midi_notes(t)] == [(0.5, 70)]
    assert b.last_insert == {"replaced_same_onset": 1, "duplicates_in_call": 0,
                             "replaced_near_onset": 0, "tails_trimmed": 0}
    b.insert_midi_notes(t, [MidiNote(pitch=42, start_beat=0.5, length_beats=0.2, velocity=60, channel=9)])
    assert [(n.velocity, n.channel) for n in b.get_midi_notes(t)] == [(60, 9)]
    b.insert_midi_notes(t, [MidiNote(pitch=42, start_beat=0.75, length_beats=0.2, velocity=60)])
    assert len(b.get_midi_notes(t)) == 2
