"""Diplo section contrast (2026-11-03, LIVE_ARDOUR.md). With the limiter driven 5 dB
everywhere before the drop, the verse sat only 1.8 LU under the drop. The replay now drives
the intro and verse less (2 dB), ramps the build back up, keeps the drop's 10.2 dB, and pulls
the verse's music bus 2 dB down, so the drop lands about 4 LU over the verse on 9.8."""
import runpy
from pathlib import Path

import stem.bridge.ardour as ardour_mod
import stem.bridge.install as install_mod
from stem import styles
from stem.tools import registry

from tests.test_replay_errors import _guide

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
LIM = "x42-dpl - Digital Peak Limiter Stereo"


def _replay(monkeypatch):
    calls = []

    def execute(tool, kw, ctx):
        calls.append((tool, kw))
        if tool == "get_style_guide":
            return _guide(kw["style"])
        return {"ok": True, "track_id": "T1"}
    monkeypatch.setattr(registry, "execute", execute)
    monkeypatch.setattr(ardour_mod, "ArdourBridge", lambda **kw: object())
    monkeypatch.setattr(install_mod, "install_bridge_impl", lambda *a, **k: {})
    g = runpy.run_path(str(EXAMPLES / "diplo_vibe_track.py"))
    assert g["ERRORS"] == []
    return g, calls


def _at(points, beat):
    """The lane's value at a beat, linear between points like Ardour's automation."""
    pts = sorted((p["beat"], p["value"]) for p in points)
    if beat <= pts[0][0]:
        return pts[0][1]
    for (b0, v0), (b1, v1) in zip(pts, pts[1:]):
        if b0 <= beat <= b1:
            return v0 if b1 == b0 else v0 + (v1 - v0) * (beat - b0) / (b1 - b0)
    return pts[-1][1]


def _lane(calls, **match):
    found = [kw["points"] for t, kw in calls if t == "write_automation"
             and all(kw.get(k) == v for k, v in match.items())]
    assert len(found) == 1, found
    return found[0]


def test_limiter_drives_the_drops_far_harder_than_the_intro_and_verse(monkeypatch):
    g, calls = _replay(monkeypatch)
    lim = _lane(calls, track_id="Master", parameter="plugin", plugin=LIM, plugin_parameter="Input Gain")
    verse, build, drop = g["VERSE"], g["BUILD1"], g["DROP1"]
    for beat in (0, 16, verse, verse + 16, build - 0.1):
        assert _at(lim, beat) == g["PRE_DROP_DRIVE"] == 2.0
    for beat in (drop, drop + 32, g["DROP2"], g["DROP2"] + 32):
        assert _at(lim, beat) == g["DROP_DRIVE"] == 10.2
    # the build ramps back up instead of jumping at its first beat
    assert _at(lim, build) < _at(lim, (build + drop) / 2) < _at(lim, drop - 0.05) == 5
    assert _at(lim, g["BREAK"]) == 3.5 and _at(lim, g["OUTRO"] + 1) == 5


def test_verse_music_sits_down_and_the_drop_gaps_survive(monkeypatch):
    g, calls = _replay(monkeypatch)
    mus = _lane(calls, track_id="Music", parameter="gain")
    verse, build = g["VERSE"], g["BUILD1"]
    assert _at(mus, verse - 1) == 0 and _at(mus, build) == 0
    for beat in (verse, verse + 16, build - 0.1):
        assert _at(mus, beat) == g["VERSE_MUSIC_DB"] == -2.0
    for drop in (g["DROP1"], g["DROP2"]):
        assert _at(mus, drop - 0.25) == -40 and _at(mus, drop) == 0 and _at(mus, drop + 8) == 0


def test_moombahton_guide_says_how_to_make_the_drop_hit():
    hint = styles.STYLES["moombahton"]["mix"]["contrast"]
    assert "3 LU" in hint and "verse" in hint and "drive" in hint
