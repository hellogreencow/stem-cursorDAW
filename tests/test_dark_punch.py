"""The dark drop's punch (2026-11-08): the dark drops measured crest 9.1 / 9.2 dB
against a 9.5 target. A soft clipper before the limiter (add_master_chain
clip_db) and a cleaner low end after auto_mix (dark.apply_punch). Mock only;
the live measurements are in LIVE_ARDOUR.md ("Dark drop punch")."""
import os
import sys

import numpy as np
import pytest

from stem import dark as DK
from stem.tools import registry

sys.path.insert(0, os.path.dirname(__file__))
from test_dark import _dark_fake, _mtt  # noqa: E402
from test_hit import G  # noqa: E402


def test_drop_two_drives_by_its_offset_and_old_drives_still_work():
    pts = DK.dark_drive_points(DK.DARK_DRIVE)
    at = {p["beat"]: p["value"] for p in pts}
    assert at[80] == DK.DARK_DRIVE["drop"]
    assert at[208] == pytest.approx(DK.DARK_DRIVE["drop"] + DK.DARK_DRIVE["drop2_offset"])
    assert at[208] < at[80]                         # drop 2 (with the grit) measured louder
    old = {k: v for k, v in DK.DARK_DRIVE.items() if k != "drop2_offset"}
    at = {p["beat"]: p["value"] for p in DK.dark_drive_points(old)}
    assert at[208] == at[80] == old["drop"]


def test_punch_moves_clean_the_low_end_and_never_boost():
    eq = DK.DARK_PUNCH_EQ
    assert set(eq) == {"Bass", "Bass Grit", "Sub"}
    for t in ("Bass", "Bass Grit"):                  # the reese leaves the sub's octave
        (b,) = eq[t]
        assert b["kind"] == "low_shelf" and b["freq_hz"] <= 120 and b["gain_db"] <= -6
    (s,) = eq["Sub"]
    assert s["kind"] == "bell" and 45 <= s["freq_hz"] <= 70 and -6 <= s["gain_db"] < 0
    assert all(b["gain_db"] < 0 for bands in eq.values() for b in bands)


def test_apply_punch_runs_add_eq_per_part_and_reports_errors():
    calls = []

    def ex(tool, kw):
        calls.append((tool, kw))
        return {"error": "no such track: Bass Grit"} if kw["track_id"] == "Bass Grit" else {"ok": True}
    r = DK.apply_punch(ex)
    assert [t for t, _ in calls] == ["add_eq"] * 3
    assert {kw["track_id"]: kw["bands"] for _, kw in calls} == DK.DARK_PUNCH_EQ
    assert r["punch"] == ["Bass", "Sub"] and r["errors"] == [{"track_id": "Bass Grit", "error": "no such track: Bass Grit"}]
    calls.clear()
    assert DK.apply_punch(ex, tracks=["Sub"])["punch"] == ["Sub"] and len(calls) == 1


def _master_chain_kw(calls):
    return [kw for t, kw in calls if t == "add_master_chain"][0]


def test_build_dark_clipper_is_an_option_off_by_default(monkeypatch):
    assert DK.DARK_CLIP_DB is None
    calls = []
    DK.build_dark(_dark_fake(calls), None, 9, groove=G)
    assert "clip_db" not in _master_chain_kw(calls)
    monkeypatch.setattr(DK, "DARK_CLIP_DB", -3.0)
    calls = []
    DK.build_dark(_dark_fake(calls), None, 9, groove=G)
    assert _master_chain_kw(calls)["clip_db"] == -3.0


def test_master_chain_schema_takes_clip_db():
    from stem.tools.mixing import MasterChain
    assert MasterChain().clip_db is None
    assert MasterChain(clip_db=-3).clip_db == -3
    with pytest.raises(Exception):
        MasterChain(clip_db=2)


def _memo_like(sr):
    """Two seconds of a tone in bursts over quiet noise: a memo the check
    passes."""
    t = np.arange(2 * sr) / sr
    return 0.3 * np.sin(2 * np.pi * 220 * t) * (np.sin(2 * np.pi * 2 * t) > 0) + \
        1e-4 * np.random.default_rng(0).standard_normal(t.size)


def _run_main(monkeypatch, argv, track):
    mod = _mtt()
    from stem.bridge import ardour as AR
    from stem.ears import analysis as A
    from stem.ears import hum as H
    order = []

    def ex(tool, kw, ctx):
        order.append((tool, kw))
        if tool == "track_from_idea":
            return track
        return {"ok": True}

    class FakeBridge:
        def __init__(self, *a, **k):
            pass

        def render_audio(self, a, b, d, n):
            order.append(("render", n))
            return {"file": "/x.wav"}
    monkeypatch.setattr(registry, "execute", ex)
    monkeypatch.setattr(AR, "ArdourBridge", FakeBridge)
    monkeypatch.setattr(H, "decode", lambda p, sr=H.SR: _memo_like(sr))
    monkeypatch.setattr(H, "voiced_share", lambda y: 0.0)
    monkeypatch.setattr(A, "load", lambda p: (np.zeros((10, 2)), 48000))
    monkeypatch.setattr(A, "integrated_lufs", lambda x, sr: -10.3)
    monkeypatch.setattr(A, "true_peak_db", lambda x, sr: -1.4)
    monkeypatch.setattr(mod.subprocess, "run", lambda *a, **k: None)
    assert mod.main(argv) == 0
    return [t if t != "render" else "render:" + kw for t, kw in order], order


DARK = {"mood": "dark", "calls": 90, "end_beat": 304, "bpm": 123.0, "sound": "surge", "drive": dict(DK.DARK_DRIVE),
        "vocal_tracks": ["Vocal Chops", "Chop Answer"],
        "sections": [{"name": "Intro", "beat": 0, "time": "0:00"}, {"name": "Drop", "beat": 80, "time": "0:39"}]}


def test_memo_to_track_punches_after_auto_mix_and_before_calibration(monkeypatch, tmp_path):
    memo = tmp_path / "m.m4a"
    memo.write_bytes(b"x")
    argv = [str(memo), str(tmp_path / "o.mp3"), "--structure", "hit", "--mood", "dark", "--auto-mix",
            "--drop-lufs", "-10.3", "--ceiling", "-1.6"]
    names, order = _run_main(monkeypatch, argv, dict(DARK))
    am = names.index("auto_mix")
    eqs = [i for i, n in enumerate(names) if n == "add_eq"]
    assert len(eqs) == 3 and all(am < i < names.index("render:drop_cal0") for i in eqs)
    assert {kw["track_id"] for t, kw in order if t == "add_eq"} == set(DK.DARK_PUNCH_EQ)
    # --no-punch: the shipped 2026-11-07 chain
    names, _ = _run_main(monkeypatch, argv + ["--no-punch"], dict(DARK))
    assert "add_eq" not in names
    # the bright hit never gets it
    bright = dict(DARK, mood="bright")
    names, _ = _run_main(monkeypatch, argv[:4] + ["--auto-mix"], bright)
    assert "add_eq" not in names


def test_sub_cut_is_a_parameter_default_unchanged():
    assert DK.DARK_SUB_CUT_DB == DK.DARK_PUNCH_EQ["Sub"][0]["gain_db"] == -4.0
    assert DK.punch_eq() == DK.DARK_PUNCH_EQ
    mid = DK.punch_eq(-2.5)
    assert mid["Sub"][0]["gain_db"] == -2.5
    assert mid["Bass"] == DK.DARK_PUNCH_EQ["Bass"] and mid["Bass Grit"] == DK.DARK_PUNCH_EQ["Bass Grit"]
    assert DK.DARK_PUNCH_EQ["Sub"][0]["gain_db"] == -4.0      # the table is not mutated
    assert "Sub" not in DK.punch_eq(0)
    for bad in (1.0, -30):
        with pytest.raises(ValueError):
            DK.punch_eq(bad)


def test_apply_punch_sub_cut_reaches_add_eq():
    calls = []
    r = DK.apply_punch(lambda t, kw: calls.append(kw) or {"ok": True}, sub_cut_db=-2.5)
    sub = [kw for kw in calls if kw["track_id"] == "Sub"][0]
    assert sub["bands"][0]["gain_db"] == -2.5 and r["sub_cut_db"] == -2.5
    calls.clear()
    r = DK.apply_punch(lambda t, kw: calls.append(kw) or {"ok": True}, sub_cut_db=0)
    assert [kw["track_id"] for kw in calls] == ["Bass", "Bass Grit"] and r["punch"] == ["Bass", "Bass Grit"]


def test_memo_to_track_sub_cut_flag(monkeypatch, tmp_path):
    memo = tmp_path / "m.m4a"
    memo.write_bytes(b"x")
    argv = [str(memo), str(tmp_path / "o.mp3"), "--structure", "hit", "--mood", "dark", "--auto-mix"]
    _, order = _run_main(monkeypatch, argv + ["--sub-cut-db", "-2.5"], dict(DARK))
    sub = [kw for t, kw in order if t == "add_eq" and kw["track_id"] == "Sub"][0]
    assert sub["bands"][0]["gain_db"] == -2.5
    _, order = _run_main(monkeypatch, argv, dict(DARK))
    sub = [kw for t, kw in order if t == "add_eq" and kw["track_id"] == "Sub"][0]
    assert sub["bands"][0]["gain_db"] == -4.0
    with pytest.raises(SystemExit):
        _run_main(monkeypatch, argv + ["--sub-cut-db", "3"], dict(DARK))
