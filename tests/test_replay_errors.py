"""Replay scripts count their failed calls and say so (2026-10-30). A replay
printed one "!!" line per failed call among ~150 calls and then just the call
count, so "0 errors" meant grepping the log; run directly, it exited 0 either
way. A failed robot voice also killed the deep house replay on a KeyError
before the mix was done. Now the last line is "N tool calls, M errors", a
direct run with errors exits 1, and a failed voice skips only the vocoder."""
import runpy
from pathlib import Path

import pytest

import stem.bridge.ardour as ardour_mod
import stem.bridge.install as install_mod
from stem.tools import registry

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


class Anything(dict):
    """A style-guide stand-in that has every part, with an empty setup."""
    def __contains__(self, key):
        return True

    def __missing__(self, key):
        return {"instrument_id": "urn:x", "preset": None}


def _guide(style):
    return {"style": style, "tempo": 120, "instruments": Anything(drums=Anything.__missing__(None, "drums")),
            "sound_setup": Anything({k: {} for k in ("bass", "lead", "vocoder_carrier")}),
            "effects_installed": {"Calf Vocoder": True}}


def _fake_tools(monkeypatch, failing=()):
    calls = []

    def execute(tool, kw, ctx):
        calls.append(tool)
        if tool == "get_style_guide":
            return _guide(kw["style"])
        if tool in failing:
            return {"error": f"{tool} broke"}
        return {"ok": True, "track_id": "T1"}
    monkeypatch.setattr(registry, "execute", execute)
    monkeypatch.setattr(ardour_mod, "ArdourBridge", lambda **kw: object())
    monkeypatch.setattr(install_mod, "install_bridge_impl", lambda *a, **k: {})
    return calls


@pytest.mark.parametrize("script", ["deep_house_track.py", "diplo_vibe_track.py",
                                    "afro_house_track.py"])
def test_clean_replay_reports_zero_errors_and_exits_normally(monkeypatch, capsys, script):
    calls = _fake_tools(monkeypatch)
    g = runpy.run_path(str(EXAMPLES / script), run_name="__main__")
    assert g["ERRORS"] == []
    assert f"{len(calls)} tool calls, 0 errors" in capsys.readouterr().out
    assert "add_marker" in calls  # it ran to the end


@pytest.mark.parametrize("script", ["deep_house_track.py", "diplo_vibe_track.py",
                                    "afro_house_track.py"])
def test_failed_calls_are_counted_and_a_direct_run_exits_1(monkeypatch, capsys, script):
    calls = _fake_tools(monkeypatch, failing=("set_plugin_parameter",))
    with pytest.raises(SystemExit) as e:
        runpy.run_path(str(EXAMPLES / script), run_name="__main__")
    assert e.value.code == 1
    out = capsys.readouterr().out
    n = calls.count("set_plugin_parameter")
    assert n > 0 and f"{len(calls)} tool calls, {n} errors" in out
    assert "failed: set_plugin_parameter" in out
    assert calls[-1] == "add_marker"  # every call still ran


@pytest.mark.parametrize("script", ["deep_house_track.py", "diplo_vibe_track.py",
                                    "afro_house_track.py"])
def test_imported_replay_leaves_the_verdict_to_the_caller(monkeypatch, script):
    _fake_tools(monkeypatch, failing=("add_marker",))
    g = runpy.run_path(str(EXAMPLES / script))  # a harness, not __main__: no exit
    assert {t for t, _ in g["ERRORS"]} == {"add_marker"}


def test_failed_robot_voice_skips_only_the_vocoder(monkeypatch, capsys):
    calls = _fake_tools(monkeypatch, failing=("render_robot_voice",))
    g = runpy.run_path(str(EXAMPLES / "deep_house_track.py"))
    assert "render_robot_voice" in calls and "add_vocoder" not in calls
    assert g["ERRORS"] == [("render_robot_voice", "render_robot_voice broke")]
    assert calls[-1] == "add_marker"


def test_vocoder_is_added_when_the_voice_renders(monkeypatch):
    calls = _fake_tools(monkeypatch)
    runpy.run_path(str(EXAMPLES / "deep_house_track.py"))
    assert calls.index("add_vocoder") > calls.index("render_robot_voice")
