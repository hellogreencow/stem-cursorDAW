"""Meter-aware bars (2026-10-16).

Until now a bar was 4 beats everywhere: Stem had no way to set the meter, and
when the session was in 3/4 or 6/8 the bridge still sized regions in 4-beat
bars. A 2-bar waltz loop (6 beats) got an 8-beat region, so duplicate_region
put the copies on beats 8, 16, 24: two silent beats after every loop, and the
loop sliding against the bar lines. "Bar 3" meant beat 8, not beat 6.

Now set_meter writes the meter, the bridge reads bars from it, and the write
tools default to one bar of the session meter. Run against the real
bridge_impl.lua under tests/lua/mock_ardour.lua and through the tools on
MockBridge.
"""
import pytest

from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge, beats_per_bar
from stem.tools.core import registry

from .luaharness import call, requires_lua, run_script, user

BEAT = 24000   # samples per beat at the mock's 120 bpm, 48 kHz


def note(pitch, start, length=0.2, velocity=100, channel=9):
    return {"pitch": pitch, "start_beat": start, "length_beats": length,
            "velocity": velocity, "channel": channel}


def waltz(bars=2):
    """kick on 1, snare on 2 and 3, eighth hats: 3 beats a bar"""
    out = []
    for b in range(bars):
        o = 3 * b
        out += [note(36, o), note(38, o + 1), note(38, o + 2)]
        out += [note(42, o + 0.5 * i) for i in range(6)]
    return out


def regions_of(step, track):
    return [(r["pos"], r["length"]) for r in step.track(track)["regions"]]


# ---------------- the bridge (real Lua) ----------------

@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_set_meter_then_a_two_bar_waltz_loops_on_the_bar_lines(tmp_path, ardour):
    steps, calls = run_script(tmp_path, [
        call("set_meter", {"divisions": 3, "note_value": 4}),
        call("get_session_overview", {}),
        call("insert_midi_notes", {"track_id": "Drums", "notes": waltz()}),
        call("duplicate_region", {"track_id": "Drums", "region_index": 0, "times": 3}),
    ], ardour=ardour)
    meter, overview, made, dup = steps
    assert meter.error is None, meter.response
    assert meter.result["meter"] == "3/4" and meter.result["previous_meter"] == "4/4"
    assert meter.result["beats_per_bar"] == 3
    assert overview.result["meter"] == "3/4"
    assert "TempoMap:set_meter=3/4" in calls and "TempoMap.update" in calls
    # before: an 8-beat region and copies on 8, 16, 24
    assert regions_of(made, "Drums") == [(0, 6 * BEAT)]
    assert dup.error is None, dup.response
    assert dup.result["copy_start_beats"] == [6, 12, 18]


@requires_lua
def test_six_eight_bars_are_three_quarter_beats(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("set_meter", {"divisions": 6, "note_value": 8}),
        call("insert_midi_notes", {"track_id": "Chords", "notes": [note(60, 0, 3.0, channel=0),
                                                                 note(64, 3, 3.0, channel=0)]}),
        call("duplicate_region", {"track_id": "Chords", "region_index": 0, "times": 1}),
    ], ardour="9")
    meter, made, dup = steps
    assert meter.result["beats_per_bar"] == 3
    assert regions_of(made, "Chords") == [(0, 6 * BEAT)]
    assert dup.result["copy_start_beats"] == [6]


@requires_lua
def test_a_meter_set_by_the_user_in_ardour_is_followed_too(tmp_path):
    steps, _ = run_script(tmp_path, [
        user("set_meter", divisions=3, note_value=4),
        call("insert_midi_notes", {"track_id": "Drums", "notes": waltz(1)}),
    ], ardour="8")
    assert regions_of(steps[1], "Drums") == [(0, 3 * BEAT)]


@requires_lua
def test_swing_tail_rule_uses_the_meter_bar_line(tmp_path):
    """A hat swung so its tail ends a hair past beat 6 in 3/4: the region stays
    2 bars (6 beats) instead of growing a third bar."""
    hats = [note(42, 0.25 * i) for i in range(23)] + [note(42, 5.8325)]
    steps, _ = run_script(tmp_path, [
        call("set_meter", {"divisions": 3, "note_value": 4}),
        call("insert_midi_notes", {"track_id": "Drums", "notes": hats}),
    ], ardour="9")
    assert regions_of(steps[1], "Drums") == [(0, 6 * BEAT)]
    assert steps[1].result["tails_trimmed"] == 1


@requires_lua
def test_set_meter_undo_restores_four_four(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("set_meter", {"divisions": 3, "note_value": 4}),
        call("undo", {}),
        call("get_session_overview", {}),
        call("insert_midi_notes", {"track_id": "Drums", "notes": waltz(1)}),
    ], ardour="9")
    assert steps[1].error is None, steps[1].response
    assert steps[2].result["meter"] == "4/4"
    assert regions_of(steps[3], "Drums") == [(0, 4 * BEAT)]


@requires_lua
def test_set_meter_refuses_a_bad_meter_and_writes_nothing(tmp_path):
    steps, calls = run_script(tmp_path, [
        call("set_meter", {"divisions": 3, "note_value": 5}),
        call("set_meter", {"divisions": 0, "note_value": 4}),
    ], ardour="9")
    assert steps[0].error and "note value" in steps[0].error
    assert steps[1].error and "numerator" in steps[1].error
    assert not any(c.startswith("TempoMap:set_meter") for c in calls)


# ---------------- the tools (MockBridge) ----------------

def ctx_with(meter=None, tempo=90.0):
    b = MockBridge(tempo=tempo)
    ctx = ToolContext(bridge=b)
    if meter:
        r = registry.execute("set_meter", {"meter": meter}, ctx)
        assert r.get("ok", True) is not False, r
    return b, ctx


def run(ctx, tool, **kw):
    r = registry.execute(tool, kw, ctx)
    return r.get("result", r) if isinstance(r, dict) else r


def track(ctx, name, instrument=None):
    r = run(ctx, "create_midi_track", name=name)
    return r.get("track_id", name)


def test_beats_per_bar_reads_the_meter():
    assert beats_per_bar("4/4") == 4 and beats_per_bar("3/4") == 3
    assert beats_per_bar("6/8") == 3 and beats_per_bar("5/8") == 2.5
    assert beats_per_bar("12/8") == 6 and beats_per_bar("nonsense") == 4


def test_set_meter_tool_reports_the_bar_length_and_undo_restores():
    b, ctx = ctx_with()
    r = run(ctx, "set_meter", meter="6/8")
    assert r["meter"] == "6/8" and r["previous_meter"] == "4/4"
    assert r["beats_per_bar"] == 3
    assert run(ctx, "get_session_overview")["beats_per_bar"] == 3
    run(ctx, "undo")
    assert b.meter == "4/4"
    assert run(ctx, "get_session_overview")["beats_per_bar"] == 4


def test_set_meter_tool_refuses_what_is_not_a_meter():
    b, ctx = ctx_with()
    r = registry.execute("set_meter", {"meter": "waltz"}, ctx)
    assert "error" in str(r).lower() and b.meter == "4/4"


def test_a_waltz_by_the_tools_in_three_four():
    b, ctx = ctx_with("3/4")
    drums, keys, bass = track(ctx, "Drums"), track(ctx, "Keys"), track(ctx, "Bass")
    d = run(ctx, "insert_drum_pattern", track_id=drums, style="waltz", bars=2)
    assert d["total_beats"] == 6 and "meter_note" not in d
    assert max(n.start_beat for n in b.notes[drums]) < 6
    p = run(ctx, "insert_chord_progression", track_id=keys, key="C", progression="I_V_vi_IV")
    assert p["total_beats"] == 12          # a chord a bar: 3 beats each, not 4
    starts = sorted({n.start_beat for n in b.notes[keys]})
    assert starts == [0, 3, 6, 9]
    run(ctx, "insert_bassline", track_id=bass, key="C", progression="I_V_vi_IV", style="pulse")
    assert sorted(n.start_beat for n in b.notes[bass]) == list(range(12))
    c = run(ctx, "insert_chord", track_id=keys, root="F", chord_type="major", start_beat=12)
    assert {n.length_beats for n in b.notes[keys] if n.start_beat == 12} == {3}
    # regions are whole 3/4 bars, so loop copies stay on the bars
    regs = b.get_regions(drums)
    assert [r["length_beats"] for r in regs] == [6]
    dup = run(ctx, "duplicate_region", track_id=drums, region_index=0, times=3)
    assert [r["position_beat"] for r in b.get_regions(drums)] == [0, 6, 12, 18]
    assert [r["length_beats"] for r in b.get_regions(keys)] == [15]


def test_a_four_four_groove_in_three_four_is_cut_to_the_bar_and_says_so():
    b, ctx = ctx_with("3/4")
    drums = track(ctx, "Drums")
    r = run(ctx, "insert_drum_pattern", track_id=drums, style="hip_hop", bars=2)
    assert "meter_note" in r and "first 3 beats" in r["meter_note"]
    assert max(n.start_beat for n in b.notes[drums]) < 6
    # the second bar starts at beat 3 with the kick
    assert any(n.pitch == 36 and n.start_beat == 3 for n in b.notes[drums])


def test_a_waltz_in_four_four_is_refused_with_the_way_out():
    b, ctx = ctx_with()
    drums = track(ctx, "Drums")
    r = registry.execute("insert_drum_pattern",
                         {"track_id": drums, "style": "waltz", "bars": 2}, ctx)
    text = str(r)
    assert "set_meter 3/4" in text
    assert not b.notes.get(drums)


def test_four_four_defaults_are_unchanged():
    b, ctx = ctx_with()
    keys = track(ctx, "Keys")
    p = run(ctx, "insert_chord_progression", track_id=keys, key="C", progression="I_V_vi_IV")
    assert p["total_beats"] == 16
    d = run(ctx, "insert_drum_pattern", track_id=track(ctx, "Drums"), style="hip_hop", bars=2)
    assert d["total_beats"] == 8 and "meter_note" not in d


def test_set_meter_flags_regions_made_under_the_old_meter():
    b, ctx = ctx_with()
    keys = track(ctx, "Keys")
    run(ctx, "insert_chord_progression", track_id=keys, key="C", progression="I_V_vi_IV")
    r = run(ctx, "set_meter", meter="3/4")
    # a 16-beat region is 5 1/3 bars of 3/4
    assert r["regions_off_bar"] and r["regions_off_bar"][0]["length_beats"] == 16
    assert "regions_note" in r


def test_playhead_bar_follows_the_meter():
    b, ctx = ctx_with("3/4", tempo=120.0)
    b.playhead = 3.0          # 6 beats at 120 bpm = the start of bar 3 in 3/4
    r = run(ctx, "get_playhead")
    assert r["bar"] == 3 and r["beat_in_bar"] == 1
