"""Vocal chop tone (2026-10-24): the default "soft" source is less buzzy than
the original formant buzz, measured on the same hook: less 2-5 kHz harmonic
harshness, a flatter (noisier, breathier) 2-8 kHz band, more air above
8 kHz, and about the same energy above 3 kHz, so the chop does not get
darker. The numbers in LIVE_ARDOUR.md come from the same measure."""
import numpy as np
import pytest

from stem import voice
from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.tools import registry

HOOK = [(70, "oh"), (69, "ay"), (67, "ya"), (65, "oh"), (67, "ay"), (70, "ya"), (72, "oh"),
        (74, "ay")]


def _events():
    ev, t = [], 0.0
    for i, (p, s) in enumerate(HOOK):
        ln = 0.5 if i % 4 == 3 else 0.24
        ev.append({"syllable": s, "start_s": t, "seconds": ln * 0.85, "pitch": p,
                   "bend": -2.0 if i % 4 == 3 else 0.0})
        t += ln + 0.05
    return ev


def _spec(x):
    m = x.mean(axis=1)
    n = 2048
    frames = [m[i:i + n] * np.hanning(n) for i in range(0, len(m) - n, n // 4)]
    P = np.abs(np.fft.rfft(np.array(frames), axis=1)) ** 2
    act = P.sum(1) > P.sum(1).max() * 1e-3
    return np.fft.rfftfreq(n, 1 / voice.SR), P[act].T


def _band(f, P, lo, hi):
    return P[(f >= lo) & (f < hi)].sum()


def _flatness(f, P, lo, hi):
    b = P[(f >= lo) & (f < hi)] + 1e-20
    return float(np.mean(np.exp(np.mean(np.log(b), 0)) / np.mean(b, 0)))


@pytest.fixture(scope="module")
def both():
    ev = _events()
    return (_spec(voice.render_vocal_chop(ev, layers=2)),
            _spec(voice.render_vocal_chop(ev, layers=2, tone="buzz")))


def test_soft_has_less_harmonic_harshness(both):
    (f, s), (_, b) = both
    harsh = lambda P: 10 * np.log10(_band(f, P, 2000, 5000) / _band(f, P, 300, 2000))
    assert harsh(b) - harsh(s) > 4


def test_soft_upper_band_is_flatter_less_comb_like(both):
    (f, s), (_, b) = both
    assert _flatness(f, s, 2000, 8000) > 2 * _flatness(f, b, 2000, 8000)


def test_soft_keeps_the_top_and_adds_air(both):
    (f, s), (_, b) = both
    top = lambda P: 10 * np.log10(_band(f, P, 3000, 20000) / P.sum())
    air = lambda P: 10 * np.log10(_band(f, P, 8000, 14000) / P.sum())
    assert top(s) > top(b) - 1.5
    assert air(s) - air(b) > 6


def test_soft_still_sings_the_pitch():
    rng = np.random.default_rng(1)
    y, _ = voice.render_sung_syllable("a", 0.4, 69, rng, scoop=0, tone="soft")
    seg = y[int(0.1 * voice.SR):int(0.3 * voice.SR)]
    spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))
    f = np.fft.rfftfreq(len(seg), 1 / voice.SR)
    low = (f > 300) & (f < 600)
    assert abs(f[low][np.argmax(spec[low])] - 440) < 8


def test_soft_does_not_clip_and_is_normalised():
    a = voice.render_vocal_chop(_events(), layers=2)
    assert 0.6 < np.max(np.abs(a)) <= 0.71
    assert np.all(np.isfinite(a))


def test_unknown_tone_is_refused():
    with pytest.raises(ValueError):
        voice.render_vocal_chop(_events(), tone="shiny")


def test_tool_takes_tone_and_reports_it(tmp_path, monkeypatch):
    monkeypatch.setenv("STEM_VOICE_DIR", str(tmp_path / "voices"))
    ctx = ToolContext(bridge=MockBridge())
    notes = [{"beat": 4, "beats": 0.5, "pitch": 67}, {"beat": 5, "beats": 0.5, "pitch": 70}]
    r = registry.execute("render_vocal_chop", {"text": "oh ay", "notes": notes}, ctx)
    assert not r.get("error"), r
    assert r["tone"] == "soft"
    r2 = registry.execute("render_vocal_chop", {"text": "oh ay", "notes": notes,
                                                "tone": "buzz", "name": "Old"}, ctx)
    assert not r2.get("error") and r2["tone"] == "buzz"
    bad = registry.execute("render_vocal_chop", {"text": "oh", "notes": notes, "tone": "x"}, ctx)
    assert bad.get("error")
