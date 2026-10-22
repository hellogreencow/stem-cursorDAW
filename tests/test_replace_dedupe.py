"""replace_midi_notes checks new notes against the notes already there, the
way inserts do (2026-10-22).

Before, replace removed the notes in its range and wrote the new ones, but
never looked at the notes just outside the range: a note quantized or moved
onto a hit just past the window (the edit tools put its edges in gaps, so a
humanized neighbour can sit outside it) sounded twice. Now a note outside
the range at the same pitch within 40 ticks (0.02 beats) of a new note is
the same hit and is replaced in the same undo step. What the call writes
back unchanged stays, so an edit to one of two stacked identical notes (a
layer the user pasted) still leaves the other.
"""
import pytest

from stem.agent.loop import ToolContext
from stem.bridge.base import MidiNote
from stem.bridge.mock import MockBridge
from stem.tools import registry

from .luaharness import lua_ardour_bridge, requires_lua


def N(p, s, l=0.5, v=100):
    return MidiNote(pitch=p, start_beat=s, length_beats=l, velocity=v)


def rows(b, t):
    return sorted((n.pitch, round(n.start_beat, 4), n.velocity) for n in b.get_midi_notes(t))


def _mock():
    b = MockBridge()
    t, _ = b.create_midi_track("Drums")
    return b, t


def _lua(tmp_path, ardour):
    b = lua_ardour_bridge(tmp_path / "s", ardour=ardour)
    return b, "Drums"


def bridges(tmp_path, ardour):
    yield _mock()


@pytest.fixture(params=["mock", "lua8", "lua9"])
def track(request, tmp_path):
    if request.param == "mock":
        b, t = _mock()
        yield b, t
        return
    pytest.importorskip("stem.bridge.ardour")
    from .luaharness import lua_binary
    if not lua_binary():
        pytest.skip("needs Lua")
    b, t = _lua(tmp_path, request.param[-1])
    yield b, t
    b.close()


def test_a_note_moved_onto_a_neighbour_outside_the_range_replaces_it(track):
    b, t = track
    # a humanized kick at 4.01 (19 ticks late), and one at 3.5 to move
    b.insert_midi_notes(t, [N(36, 0.0), N(36, 3.5), N(36, 4.01, v=90)])
    b.last_replace = None
    # the range [3.25, 3.75) holds only the 3.5 kick; it moves to 4.0
    b.replace_midi_notes(t, [N(36, 4.0, v=110)], 3.25, 3.75)
    assert rows(b, t) == [(36, 0.0, 100), (36, 4.0, 110)]
    assert b.last_replace["replaced_near_onset"] == 1
    assert b.last_replace["replaced_same_onset"] == 0


def test_an_exact_hit_outside_the_range_is_replaced_and_one_undo_restores_it(track):
    b, t = track
    b.insert_midi_notes(t, [N(38, 1.0), N(38, 2.0, v=80)])
    before = rows(b, t)
    a = b.replace_midi_notes(t, [N(38, 2.0, v=120)], 0.5, 1.5)
    assert rows(b, t) == [(38, 2.0, 120)]
    assert b.last_replace["replaced_same_onset"] == 1
    assert b.undo(a) is not False
    assert rows(b, t) == before


def test_other_pitches_and_far_notes_stay(track):
    b, t = track
    b.insert_midi_notes(t, [N(36, 1.0), N(42, 2.0), N(38, 2.05)])
    b.replace_midi_notes(t, [N(38, 2.0)], 0.5, 1.5)
    # 42 is another pitch; the 38 at 2.05 is 96 ticks away: a flam, kept
    assert rows(b, t) == [(38, 2.0, 100), (38, 2.05, 100), (42, 2.0, 100)]
    assert b.last_replace["replaced_same_onset"] == b.last_replace["replaced_near_onset"] == 0


def test_stacked_identical_notes_written_back_stay(track):
    b, t = track
    # a layer the user pasted: two identical notes (replace writes as given)
    b.replace_midi_notes(t, [N(60, 0.0), N(60, 0.0), N(64, 1.0)], 0.0, None)
    assert len(rows(b, t)) == 3
    # an edit of one copy: keep one, change the other
    b.replace_midi_notes(t, [N(60, 0.0), N(60, 0.0, v=50), N(64, 1.0)], 0.0, None)
    assert rows(b, t) == [(60, 0.0, 50), (60, 0.0, 100), (64, 1.0, 100)]


def test_edit_tool_reports_the_replaced_neighbour():
    b, t = _mock()
    ctx = ToolContext(bridge=b)
    b.insert_midi_notes(t, [N(36, 3.5), N(36, 4.01)])
    r = registry.execute("edit_midi_notes", {"track_id": t, "edits": [
        {"pitch": 36, "start_beat": 3.5, "new_start_beat": 4.0}]}, ctx)
    assert not r.get("error"), r
    assert r["replaced_existing"] == 1 and r["replaced_near_onset"] == 1
    assert "within 0.02 beats" in r["note"]
    assert rows(b, t) == [(36, 4.0, 100)]
