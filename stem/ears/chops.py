"""Vocal chops of a real voice memo, tuned to the hook (2026-11-04).

The hit's sung vocal was Stem's formant "robot" voice, the element most
likely to make Oli say the song "sounds like shit": a synthetic voice with
dead-flat pitch and fixed formants. His own memo is a real human source, so
the hit now sings with it: each hook note gets one of his syllables ("pon"
on the long notes, "cha" on the short ones), run through a tuned resonator
(a feedback comb filter at the note's pitch plus one an octave up, the
classic way to make an unpitched or whispered voice ring at a pitch), which
keeps his consonant and vowel colour and rings on as long as the note. The
result is one stereo WAV for the whole song, placed at beat 0 with
import_audio_clip, so it lives in Ardour as an ordinary audio region.

Pure numpy/scipy; no Ardour needed to build the audio (tested in
tests/test_hit_sound.py).
"""
from __future__ import annotations

import numpy as np

SR = 48000


def midi_hz(p):
    return 440.0 * 2 ** ((p - 69) / 12.0)


def resonate(x, hz, feedback=0.995, sr=SR, ring_s=0.0):
    """Karplus-Strong style comb y[n] = x[n] + g*(y[n-T] + y[n-T-1])/2: the
    loop's two-tap average makes the upper harmonics die faster than the low
    ones, as in a plucked string or a resonating throat, instead of the
    buzzy flat comb. T + 1/2 = sr/hz (T a whole sample: under 4 cents of
    error below 600 Hz at 48 kHz). Runs for the excitation plus ring_s
    seconds; DC removed."""
    from scipy import signal
    T = max(2, int(round(sr / hz - 0.5)))
    x = np.concatenate([np.asarray(x, float), np.zeros(int(ring_s * sr))])
    a = np.zeros(T + 2)
    a[0], a[T], a[T + 1] = 1.0, -feedback / 2, -feedback / 2
    y = signal.lfilter([1.0 - feedback], a, x)
    b2, a2 = signal.butter(2, 0.6 * hz / (sr / 2), "highpass")   # the loop also passes DC
    return signal.lfilter(b2, a2, y - np.mean(y))


def chop(seg, pitch, seconds, sr=SR, dry=0.25, octave=0.35):
    """One tuned chop: the syllable `seg` ringing at MIDI `pitch` for
    `seconds` (5 ms attack, 60 ms release), peak 1."""
    n = max(int(seconds * sr), 64)
    seg = np.asarray(seg, float)[:n]
    seg = seg * np.minimum(1.0, np.arange(seg.size) / (0.003 * sr))
    hz = midi_hz(pitch)
    ring = max(0.0, (n - seg.size) / sr)
    fit = lambda v: np.pad(v, (0, max(0, n - v.size)))[:n]
    y = fit(resonate(seg, hz, ring_s=ring)) + octave * fit(resonate(seg, 2 * hz, 0.985, ring_s=ring))
    d = np.zeros(n)
    d[:seg.size] = seg
    y = y / (np.max(np.abs(y)) + 1e-12) + dry * d / (np.max(np.abs(d)) + 1e-12)
    t = np.arange(n) / sr
    env = np.minimum(1.0, t / 0.005) * np.minimum(1.0, (seconds - t) / 0.06).clip(0, 1)
    y = y * env
    return y / (np.max(np.abs(y)) + 1e-12)


def pick_syllable(hits, length_beats, k):
    """Index into hits: pons for notes of 1/2 beat or longer, chas for the
    short ones, rotating through them (k = the note's index)."""
    want = "pon" if length_beats >= 0.5 else "cha"
    idx = [i for i, h in enumerate(hits) if h.get("part") == want] or list(range(len(hits)))
    return idx[k % len(idx)]


def render(memo, hits, notes, bpm, sr=SR, width_ms=9.0, seconds=None):
    """(stereo array, info) of the chops: notes [{"beat", "pitch", "beats"}]
    on a song at `bpm`; hits [{"start", "end", "part"}] are the memo's
    syllables (stem.ears.hum.transcribe_vocal_perc) in memo seconds."""
    memo = np.asarray(memo, float)
    if memo.ndim > 1:
        memo = memo.mean(axis=1)
    spb = 60.0 / bpm
    end = max((n["beat"] + n["beats"]) for n in notes) * spb + 0.5 if notes else 1.0
    total = int((seconds or end) * sr)
    out = np.zeros((total, 2))
    used = {"pon": 0, "cha": 0}
    dly = int(width_ms / 1000 * sr)
    for k, n in enumerate(sorted(notes, key=lambda n: n["beat"])):
        h = hits[pick_syllable(hits, n["beats"], k)]
        used[h.get("part", "pon")] = used.get(h.get("part", "pon"), 0) + 1
        a, b = int(h["start"] * sr), int(min(h["end"], h["start"] + 0.35) * sr)
        dur = n["beats"] * spb
        y = chop(memo[a:b], n["pitch"], dur, sr) * (n.get("gain", 1.0))
        i = int(n["beat"] * spb * sr)
        j = min(total, i + y.size)
        if i >= total:
            continue
        out[i:j, 0] += y[: j - i]
        jj = min(total, i + dly + y.size)
        if i + dly < total:
            out[i + dly:jj, 1] += y[: jj - i - dly]      # a few ms later on the right: width
    pk = np.max(np.abs(out)) + 1e-12
    return out / pk * 0.5, {"chops": len(notes), "syllables": used, "seconds": round(total / sr, 2)}


def jitter_cents(x, sr=SR):
    """Median frame-to-frame pitch movement (cents) of the voiced part of x,
    by autocorrelation on 40 ms frames: ~0 for a synthetic voice with a flat
    pitch, several cents for a real one."""
    x = np.asarray(x, float)
    if x.ndim > 1:
        x = x.mean(axis=1)
    n, hop = int(0.04 * sr), int(0.01 * sr)
    f0 = []
    for i in range(0, x.size - n, hop):
        fr = x[i:i + n] * np.hanning(n)
        if np.sqrt(np.mean(fr ** 2)) < 1e-3:
            f0.append(np.nan)
            continue
        ac = np.fft.irfft(np.abs(np.fft.rfft(fr, 2 * n)) ** 2)[:n]
        lo, hi = int(sr / 1000), int(sr / 70)
        j = lo + int(np.argmax(ac[lo:hi]))
        f0.append(sr / j if ac[j] > 0.4 * ac[0] else np.nan)
    f0 = np.array(f0)
    d = 1200 * np.abs(np.diff(np.log2(f0)))
    d = d[np.isfinite(d) & (d < 100)]
    return float(np.median(d)) if d.size else float("nan")
