"""A new memo is not a studio take (2026-11-09): hum.condition fixes a DC
offset, handling rumble and short bumps (a tap on the phone) before anything
listens, and warns about what it cannot fix; memo_to_track prints the check,
has --check, and refuses a memo with no sound. Synthetic memos with ground
truth (stem/ears/synth_hum.py); no Ardour."""
import json
import os
import sys

import numpy as np
import pytest
from scipy.signal import resample_poly

from stem.ears import hum as H
from stem.ears import synth_hum as Y

sys.path.insert(0, os.path.dirname(__file__))
from test_dark import _mtt  # noqa: E402


def _vp(seed=3):
    y, truth = Y.vocal_perc(seed=seed)
    return resample_poly(y, 1, 2), [t[0] for t in truth]


def _f1(y, ref):
    return H.match_onsets(ref, [s[0] for s in H.syllable_onsets(y)], 0.05)[3]


def _norm(y):
    return y / np.max(np.abs(y)) * 0.9


def _bump(y, at_s, seed=0):
    y = y.copy()
    i, n = int(at_s * H.SR), int(0.008 * H.SR)
    y[i:i + n] += np.random.default_rng(seed).normal(0, 1, n) * 8
    return y


def test_a_clean_memo_passes_through_untouched():
    y, _ = _vp()
    c, rep = H.condition(y)
    assert np.array_equal(c, _norm(y))                 # exactly the old load_audio result
    assert rep["applied"] == [] and rep["warnings"] == []
    assert rep["snr_db"] > 30 and rep["active_s"] > 2


@pytest.mark.parametrize("at_s", [0.05, 3.0])
def test_a_tap_on_the_phone_no_longer_hides_the_whole_memo(at_s):
    y, ref = _vp()
    tapped = _bump(y, at_s)
    assert _f1(_norm(tapped), ref) < 0.2                # before: the tap is "the loudest", the voice is breath
    c, rep = H.condition(tapped)
    assert _f1(c, ref) >= 0.95
    assert len(rep["applied"]) == 1 and "bump" in rep["applied"][0]
    assert abs(float(rep["applied"][0].split(" at ")[1].split(" s")[0]) - at_s) <= 0.03     # where it was


def test_find_bumps_ignores_sung_syllables():
    y, _ = _vp(seed=4)
    assert H.find_bumps(_norm(y)) == []
    b = H.find_bumps(_norm(_bump(y, 2.0)))
    assert len(b) == 1 and b[0][0] <= int(2.0 * H.SR) < b[0][1] and (b[0][1] - b[0][0]) / H.SR <= 0.08


def test_a_hummed_melody_with_a_tap_keeps_its_notes():
    y, truth = Y.hum()
    y = resample_poly(y, 1, 2)
    c, rep = H.condition(_bump(y, 0.1))
    raw = H.transcribe_melody(c)
    assert H.match_onsets([t[0] for t in truth], [n["start"] for n in raw], 0.05)[3] >= 0.9
    assert "bump" in rep["applied"][0]


def test_dc_offset_and_rumble_are_removed_and_named():
    y, ref = _vp()
    c, rep = H.condition(y + 0.2)
    assert abs(np.mean(c)) < 1e-3 and rep["applied"][0].startswith("dc offset removed")
    t = np.arange(y.size) / H.SR
    c, rep = H.condition(y + 1.5 * np.sin(2 * np.pi * 12 * t))
    assert any(a.startswith("rumble under 60 Hz cut") for a in rep["applied"]) and _f1(c, ref) >= 0.95


def test_noisy_memo_is_flagged_and_still_heard():
    y, ref = _vp()
    sig = np.sqrt(np.mean(y[np.abs(y) > 0.01] ** 2))
    noisy = y + np.random.default_rng(1).normal(0, sig / 10 ** (10 / 20), y.size)      # SNR 10 dB
    c, rep = H.condition(noisy)
    assert any(w.startswith("noisy") for w in rep["warnings"]) and rep["applied"] == []
    assert _f1(c, ref) >= 0.9                           # the onset detector copes; nothing to fix
    quiet20 = y + np.random.default_rng(1).normal(0, sig / 10 ** (20 / 20), y.size)
    assert not any(w.startswith("noisy") for w in H.condition(quiet20)[1]["warnings"])


def test_short_quiet_and_silent_memos_are_named():
    y, _ = _vp()
    assert any(w.startswith("short") for w in H.condition(y[: int(0.5 * H.SR)])[1]["warnings"])
    rep = H.condition(y * 0.003)[1]
    assert rep["peak_dbfs"] < -40 and any(w.startswith("quiet") for w in rep["warnings"])
    c, rep = H.condition(np.zeros(1000))
    assert rep["active_s"] == 0.0 and rep["warnings"] == ["silent: the memo has no sound in it"] and not c.any()
    json.dumps(rep)                                     # printable as is


def test_load_audio_is_load_memo(monkeypatch):
    y, _ = _vp()
    monkeypatch.setattr(H, "decode", lambda p, sr=H.SR: _bump(y, 1.0))
    a = H.load_audio("m.m4a")
    b, rep = H.load_memo("m.m4a")
    assert np.array_equal(a, b) and "bump" in rep["applied"][0] and np.max(np.abs(a)) == pytest.approx(0.9)


def _main(monkeypatch, sig, argv):
    mod = _mtt()
    monkeypatch.setattr(H, "decode", lambda p, sr=H.SR: sig)
    from stem.tools import registry

    def boom(*a, **k):
        raise AssertionError("no Stem call for this memo")
    monkeypatch.setattr(registry, "execute", boom)
    return mod.main(argv)


def test_memo_to_track_check_only(monkeypatch, capsys, tmp_path):
    y, _ = _vp()
    rc = _main(monkeypatch, _bump(y, 1.0), ["m.m4a", str(tmp_path / "o.mp3"), "--check"])
    out = capsys.readouterr()
    assert rc == 0 and "memo check:" in out.err
    assert "bump" in json.loads(out.out)["memo_check"]["applied"][0]


def test_memo_to_track_refuses_a_memo_with_no_sound(monkeypatch, capsys, tmp_path):
    rc = _main(monkeypatch, np.zeros(48000), ["m.m4a", str(tmp_path / "o.mp3"), "--structure", "hit"])
    r = json.loads(capsys.readouterr().out)
    assert rc == 2 and r["error"].startswith("the memo has no usable sound") and "silent" in r["error"]
