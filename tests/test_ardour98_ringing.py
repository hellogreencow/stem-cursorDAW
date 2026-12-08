"""Ardour 9.8 can leave a cut MIDI note ringing; Stem says so and can fix it.

Live (LIVE_ARDOUR.md, "Ardour 9.8 lost note-off"): an imported 16-beat loop with
60@6 for 4 beats, a region stacked on it at beat 8, and any third region
elsewhere bounced as 60@6/18 on 9.8 (the note rang to the end of the range)
and 60@6/2 on 8.12. Traced to 9.8's MidiStateTracker::resolve_state writing
2032 invalid poly-pressure events at each such boundary; RTMidiBuffer::read
stops the cycle at the first one, so a note-off queued behind them is lost.
That happens when another region is processed between the cut note's region
and the region above (bridge_impl.lua, ardour_98 / may_ring_on). Ending the
note one tick before the cut played right on both versions.

The mock layers regions the way Playlist::relayer does and reports
ARDOUR.revision as the Debian packages do ("9.8.0~ds-1" / "8.12.0~ds-1").
"""
import pytest

from stem.agent.loop import ToolContext
from stem.bridge.base import MidiNote
from stem.bridge.mock import MockBridge
from stem.tools.core import registry

from .luaharness import call, requires_lua, run_script, user

BEAT = 24000
TPB = 1920


def note(pitch, start, length=1.0, velocity=100):
    return {"pitch": pitch, "start_beat": start, "length_beats": length,
            "velocity": velocity, "channel": 0}


LOOP = [note(36, 0), note(36, 4), note(60, 6, 4), note(36, 8), note(36, 12)]


def layout(*stacks, loop=LOOP, loop_at=0):
    """A 16-beat loop with regions the user put on the track at `stacks`
    (beats; each 4 beats long, added in that order)."""
    steps = [
        user("draw_region", track="Chords", samples=16 * BEAT, position_beats=loop_at),
        call("insert_midi_notes", {"track_id": "Chords", "notes": loop}),
    ]
    for at in stacks:
        steps.append(user("stack_region", track="Chords", position_beats=at, length_beats=4,
                          notes=[[72, at, 1], [72, at + 2, 1]]))
    return steps


def read(tmp_path, steps, **profile):
    steps, _ = run_script(tmp_path, steps + [
        call("get_midi_notes", {"track_id": "Chords"}),
        call("get_regions", {"track_id": "Chords"}),
    ], **profile)
    notes, regions = steps[-2], steps[-1]
    assert notes.error is None, notes.response
    assert regions.error is None, regions.response
    return notes.result, regions.result["regions"]


def sixty(result):
    return next(n for n in result["notes"] if n["pitch"] == 60)


@requires_lua
def test_98_flags_the_note_that_rang_on_live(tmp_path):
    res, regions = read(tmp_path, layout(8, 20))
    n = sixty(res)
    assert n["audible_length_beats"] == pytest.approx(2)
    assert n["may_ring_on"] is True
    assert n["ring_cut_beat"] == pytest.approx(8)
    assert n["ring_safe_length_beats"] == pytest.approx(2 - 1 / TPB)
    assert res["ringing"] == 1
    # only that note: nothing else in the loop is cut
    assert [m for m in res["notes"] if m.get("may_ring_on")] == [n]
    loop = next(g for g in regions if g["position_beat"] == 0)
    assert loop["ringing_notes"] == 1
    assert all(g["ringing_notes"] == 0 for g in regions if g is not loop)


@requires_lua
@pytest.mark.parametrize("revision", ["8.12.0~ds-1", "9.7", "9.9", "10.0.0"])
def test_other_versions_are_not_flagged(tmp_path, revision):
    """8.12 played 60@6/2 live; 9.7 has no poly-pressure pass; the fix is
    upstream for whatever comes after 9.8."""
    ardour = "8" if revision.startswith("8") else "9"
    res, regions = read(tmp_path, layout(8, 20), ardour=ardour, revision=revision)
    n = sixty(res)
    assert n["audible_length_beats"] == pytest.approx(2)
    assert "may_ring_on" not in n
    assert res["ringing"] == 0
    assert all(g["ringing_notes"] == 0 for g in regions)


@requires_lua
@pytest.mark.parametrize("version", ["9.8", "9.8.0~ds-1", "9.8-23-gabc1234"])
def test_98_revision_spellings(tmp_path, version):
    res, _ = read(tmp_path, layout(8, 20), revision=version)
    assert sixty(res).get("may_ring_on") is True


@requires_lua
def test_98_two_regions_are_fine(tmp_path):
    """Live on 9.8: with just the loop and the region on top, 60 stopped at 8."""
    res, regions = read(tmp_path, layout(8))
    assert sixty(res)["audible_length_beats"] == pytest.approx(2)
    assert "may_ring_on" not in sixty(res)
    assert res["ringing"] == 0


@requires_lua
def test_98_third_region_earlier_in_the_playlist_is_fine(tmp_path):
    """Live on 9.8: the third region BEFORE the loop (so the loop is processed
    straight after the region on top) gave 60@10/2. Loop at 4, top at 12,
    third at 0."""
    loop = [dict(n, start_beat=n["start_beat"] + 4) for n in LOOP]
    res, _ = read(tmp_path, layout(12, 0, loop=loop, loop_at=4))
    n = sixty(res)
    assert n["start_beat"] == pytest.approx(10)
    assert n["audible_length_beats"] == pytest.approx(2)
    assert "may_ring_on" not in n


@requires_lua
def test_98_transparent_region_on_top_cuts_nothing(tmp_path):
    """Regions Stem draws on 9.x are transparent (session option
    draw-opaque-midi-regions, off by default; live 2026-10-08). Nothing is cut,
    so nothing can ring on."""
    steps = layout(8, 20) + [user("region_set", track="Chords", position_beats=8, opaque=False)]
    res, _ = read(tmp_path, steps)
    assert "audible_length_beats" not in sixty(res)
    assert res["ringing"] == 0


@requires_lua
def test_98_muted_middle_region_does_not_count(tmp_path):
    """Muted regions are not rendered at all, so they write nothing at the
    boundary."""
    steps = layout(8, 20) + [user("region_set", track="Chords", position_beats=20, muted=True)]
    res, _ = read(tmp_path, steps)
    assert "may_ring_on" not in sixty(res)


@requires_lua
def test_98_note_ending_before_the_cut_is_not_flagged(tmp_path):
    """The fix: 60@6 ending one tick before 8. Live on 9.8 it played
    60@6/1.99948 with the third region present; ending exactly ON 8 still rang
    (its own note-off at 8 is under the region above, so the boundary
    resolves it)."""
    short = [n for n in LOOP if n["pitch"] != 60] + [note(60, 6, 2 - 1 / TPB)]
    res, _ = read(tmp_path, layout(8, 20, loop=short))
    n = sixty(res)
    assert "audible_length_beats" not in n
    assert "may_ring_on" not in n
    at_cut = [n for n in LOOP if n["pitch"] != 60] + [note(60, 6, 2)]
    res, _ = read(tmp_path, layout(8, 20, loop=at_cut))
    assert "may_ring_on" not in sixty(res)  # not cut at all by Stem's rule (ends at 8)


# ---- tools layer -------------------------------------------------------

class Ringing98(MockBridge):
    """MockBridge whose MIDI read marks 60@6 the way the 9.8 bridge does,
    until the note is shortened."""

    def get_midi_notes(self, track_id):
        out = []
        for n in super().get_midi_notes(track_id):
            if n.pitch == 60 and abs(n.start_beat - 6) < 1e-6 and n.length_beats > 2:
                n = MidiNote(n.pitch, n.start_beat, n.length_beats, n.velocity, n.channel,
                             audible_length_beats=2.0, region_id=n.region_id,
                             may_ring_on=True, ring_safe_length_beats=2 - 1 / TPB)
            out.append(n)
        return out


def _ctx():
    b = Ringing98()
    ctx = ToolContext(bridge=b)
    tid, _ = b.create_midi_track("Keys")
    return b, ctx, tid


def test_get_midi_notes_tool_warns_and_marks_the_note():
    b, ctx, tid = _ctx()
    b.insert_midi_notes(tid, [MidiNote(60, 6, 4), MidiNote(36, 0, 1)], 0.0)
    r = registry.execute("get_midi_notes", {"track_id": tid}, ctx)
    n = next(x for x in r["notes"] if x["pitch"] == 60)
    assert n["may_ring_on"] is True
    assert n["ring_safe_length_beats"] == pytest.approx(2 - 1 / TPB)
    assert r["ringing"] == 1
    assert "9.8" in r["ringing_warning"] and "end_ringing_notes" in r["ringing_warning"]
    assert "may_ring_on" not in next(x for x in r["notes"] if x["pitch"] == 36)


def test_no_warning_when_nothing_rings():
    b, ctx, tid = _ctx()
    b.insert_midi_notes(tid, [MidiNote(36, 0, 1)], 0.0)
    r = registry.execute("get_midi_notes", {"track_id": tid}, ctx)
    assert "ringing_warning" not in r and "ringing" not in r


def test_a_change_that_leaves_a_note_ringing_says_so():
    b, ctx, tid = _ctx()
    r = registry.execute("insert_midi_notes", {"track_id": tid, "notes": [
        {"pitch": 60, "start_beat": 6, "length_beats": 4}]}, ctx)
    assert "error" not in r, r
    assert r["notes_may_ring_on"] == [{"track_id": tid, "pitch": 60, "start_beat": 6.0}]
    assert "end_ringing_notes" in r["ringing_warning"]
    # a later change that leaves it as it was does not repeat the warning
    r2 = registry.execute("insert_midi_notes", {"track_id": tid, "notes": [
        {"pitch": 36, "start_beat": 0, "length_beats": 1}]}, ctx)
    assert "notes_may_ring_on" not in r2 and "ringing_warning" not in r2


def test_end_ringing_notes_shortens_only_those_and_undoes_in_one_step():
    b, ctx, tid = _ctx()
    b.insert_midi_notes(tid, [MidiNote(60, 6, 4), MidiNote(36, 0, 1), MidiNote(64, 6, 4)], 0.0)
    r = registry.execute("end_ringing_notes", {"track_id": tid}, ctx)
    assert "error" not in r, r
    assert r["notes_changed"] == 1
    assert r["ended"] == [{"pitch": 60, "start_beat": 6, "length_beats": pytest.approx(2 - 1 / TPB, abs=1e-6)}]
    assert r["verified"]["changed"] is True
    assert r["undo"]["available"] is True
    notes = {(n.pitch, n.start_beat): n for n in b.get_midi_notes(tid)}
    assert notes[(60, 6)].length_beats == pytest.approx(2 - 1 / TPB, abs=1e-6)
    assert notes[(64, 6)].length_beats == 4          # not at risk: untouched
    assert not any(n.may_ring_on for n in notes.values())
    assert "ringing_warning" not in r
    u = registry.execute("undo", {"action_id": r["undo"]["action_id"]}, ctx)
    assert "error" not in u, u
    back = {(n.pitch, n.start_beat): n for n in b.get_midi_notes(tid)}
    assert back[(60, 6)].length_beats == 4


def test_end_ringing_notes_with_nothing_at_risk_is_a_noop():
    b, ctx, tid = _ctx()
    b.insert_midi_notes(tid, [MidiNote(36, 0, 1)], 0.0)
    r = registry.execute("end_ringing_notes", {"track_id": tid}, ctx)
    assert r.get("noop") is True
    assert r["undo"]["available"] is False


def test_system_prompt_tells_the_agent_what_to_do():
    from stem.agent.loop import SYSTEM
    assert "ringing_warning" in SYSTEM and "end_ringing_notes" in SYSTEM
