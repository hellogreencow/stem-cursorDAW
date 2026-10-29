"""Replay scripts stop with a plain reason when a style guide lacks a part
(2026-10-29). In a fresh Ardour without Stem's drum kits, the deep house
replay died on ``KeyError: 'drums'`` a page after the guide had already said
``missing: ['drums']`` and how to fix it."""
import runpy
from pathlib import Path

import pytest

import stem.bridge.ardour as ardour_mod
import stem.bridge.install as install_mod
from stem.styles import missing_parts_message
from stem.tools import registry

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def test_message_names_the_missing_parts_and_the_hint():
    g = {"style": "french house", "instruments": {"bass": {}}, "missing": ["drums"],
         "install_hint": "run `python -m stem.kits install`"}
    msg = missing_parts_message(g, ("drums", "bass", "stabs"))
    assert "french house" in msg and "drums, stabs" in msg
    assert "stem.kits install" in msg


def test_no_message_when_every_part_is_there():
    g = {"style": "deep house", "instruments": {"drums": {}, "bass": {}}}
    assert missing_parts_message(g, ("drums", "bass")) is None


def test_message_without_a_hint_still_says_what_to_do():
    msg = missing_parts_message({"instruments": {}}, ("drums",))
    assert "drums" in msg and "LIVE_ARDOUR.md" in msg


def _fake_tools(monkeypatch, guides):
    calls = []

    def execute(tool, kw, ctx):
        calls.append(tool)
        if tool == "get_style_guide":
            return guides[kw["style"]]
        return {}
    monkeypatch.setattr(registry, "execute", execute)
    monkeypatch.setattr(ardour_mod, "ArdourBridge", lambda **kw: object())
    monkeypatch.setattr(install_mod, "install_bridge_impl", lambda *a, **k: {})
    return calls


FULL = {"drums": {"instrument_id": "x", "preset": None}, "bass": {}, "keys": {}, "pad": {}}


@pytest.mark.parametrize("script,guides", [
    ("deep_house_track.py", {
        "deep house": {"style": "deep house", "instruments": FULL},
        "french house": {"style": "french house", "instruments": {"bass": {}},
                         "missing": ["drums"], "install_hint": "python -m stem.kits install"}}),
    ("diplo_vibe_track.py", {
        "diplo": {"style": "moombahton", "instruments": {"bass": {}},
                  "missing": ["drums"], "install_hint": "python -m stem.kits install"}}),
])
def test_replays_stop_before_touching_the_session(monkeypatch, script, guides):
    calls = _fake_tools(monkeypatch, guides)
    with pytest.raises(SystemExit) as e:
        runpy.run_path(str(EXAMPLES / script))
    assert "drums" in str(e.value) and "stem.kits install" in str(e.value)
    assert "create_midi_track" not in calls
