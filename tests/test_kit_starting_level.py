"""Starting level of a drum-kit track (2026-10-14).

Live on stock Ardour 8.12 and 9.8 (LIVE_ARDOUR.md, 2026-10-14): in a default
chat beat (AVL kit drums, Reasonable Synth bass and chords, every fader at
0 dB) the chords came out 8 LU under the drums and 9 dB RMS under, because the
kit's samples play far hotter than the synth at the velocities Stem writes.
A track that loads a sampled kit now starts its fader at -4 dB, inside the
creation itself, and says so.
"""
import math

import pytest

from stem.tools import core

from .luaharness import call, requires_lua, run_script
from .test_drum_kits import (AVL, DEBIAN_STOCK, GMSYNTH, REASONABLE, Ctx, FakeBridge,
                             create, route)

KIT_DB = -4


def db(coeff):
    return 20 * math.log10(coeff)


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_a_kit_track_starts_with_its_fader_down(tmp_path, ardour):
    steps, _ = run_script(tmp_path, [create("Beat", "gm:drums")],
                          ardour=ardour, plugins=DEBIAN_STOCK + [AVL])
    r = steps[-1].result
    assert r["drum_kit"] is True
    assert r["starting_gain_db"] == KIT_DB
    assert db(route(steps[-1], "Beat")["gain"]) == pytest.approx(KIT_DB, abs=1e-6)


@requires_lua
def test_a_kit_asked_for_by_its_id_starts_down_too(tmp_path):
    steps, _ = run_script(tmp_path, [create("Kit", AVL)], plugins=DEBIAN_STOCK + [AVL])
    assert steps[-1].result["starting_gain_db"] == KIT_DB
    assert db(route(steps[-1], "Kit")["gain"]) == pytest.approx(KIT_DB, abs=1e-6)


@requires_lua
@pytest.mark.parametrize("instrument_id,plugins", [
    (None, DEBIAN_STOCK),                    # bass / chords on Reasonable Synth
    ("gm:drums", DEBIAN_STOCK),              # no kit: tones, level untouched
    ("gm:drums", DEBIAN_STOCK + [GMSYNTH]),  # GMSynth's own drums are balanced
    ("gm:33", DEBIAN_STOCK + [GMSYNTH, AVL]),
])
def test_other_instruments_keep_unity_gain(tmp_path, instrument_id, plugins):
    steps, _ = run_script(tmp_path, [create("Beat", instrument_id)], plugins=plugins)
    assert "starting_gain_db" not in steps[-1].result
    assert route(steps[-1], "Beat")["gain"] == pytest.approx(1.0)


@requires_lua
def test_the_starting_level_adds_no_undo_step(tmp_path):
    steps, _ = run_script(tmp_path, [create("Beat", "gm:drums"), call("undo")],
                          plugins=DEBIAN_STOCK + [AVL])
    created, undone = steps
    assert created.result["undoable"] is True
    # one undo takes the whole track away, starting level and all
    assert undone.result.get("ok", True) is not False
    assert not any(r["name"] == "Beat" for r in undone.state["routes"])


@requires_lua
def test_set_track_gain_after_a_kit_reports_the_starting_level(tmp_path):
    steps, _ = run_script(tmp_path, [create("Beat", "gm:drums"),
                                     call("set_track_gain", {"track_id": "Beat", "gain_db": 0})],
                          plugins=DEBIAN_STOCK + [AVL])
    assert steps[-1].result["previous_gain_db"] == pytest.approx(KIT_DB, abs=1e-6)
    assert route(steps[-1], "Beat")["gain"] == pytest.approx(1.0)


def test_the_tool_passes_the_starting_level_on_with_a_note():
    b = FakeBridge({"create_midi_track": {
        "track_id": "Drums", "action_id": "j1", "undoable": True, "instrument": True,
        "instrument_id": AVL, "instrument_name": "Black Pearl Drumkit",
        "requested_id": "gm:drums", "preset": "", "drum_kit": True,
        "drum_channel": "any", "starting_gain_db": KIT_DB}})
    out = core.create_midi_track(core.CreateTrack(name="Drums", instrument_id="gm:drums"),
                                 Ctx(b))
    assert out["starting_gain_db"] == KIT_DB
    assert "-4 dB" in out["level_note"] and "set_track_gain" in out["level_note"]


def test_no_level_note_when_the_bridge_sets_no_starting_level():
    b = FakeBridge({"create_midi_track": {
        "track_id": "Keys", "action_id": "j1", "undoable": True, "instrument": True,
        "instrument_id": REASONABLE, "instrument_name": "ACE Reasonable Synth",
        "preset": ""}})
    out = core.create_midi_track(core.CreateTrack(name="Keys"), Ctx(b))
    assert "starting_gain_db" not in out and "level_note" not in out
