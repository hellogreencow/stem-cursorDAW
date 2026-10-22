"""A robot voice Stem renders itself, for a vocoder's modulator input.

A vocoder (Calf Vocoder) makes a synth "talk": it splits a modulator signal
(normally a voice) into bands, follows each band's level, and imposes those
levels on the same bands of a carrier synth. The modulator's pitch does not
matter, only how its spectrum moves: vowels are peaks at formant
frequencies, consonants are bursts of noise. So Stem does not need a
recorded voice (or anyone's copyrighted vocal): it renders one from text
with a tiny formant synthesizer. Each syllable is a buzz shaped by the
vowel's three formants (additive synthesis, the formant envelope evaluated
at every harmonic), led and closed by consonant noise or a voiced glide.
The result is intelligible-ish robot speech, which is all a vocoder needs.

Pure numpy; writes a mono 24-bit WAV.
"""
import math
import os
import re
import wave
from typing import List, Optional, Sequence, Tuple

import numpy as np

SR = 48000
F0 = 110.0  # buzz pitch; the carrier sets the pitch the listener hears

#: vowel -> (F1, F2, F3) in Hz (Peterson & Barney averages, male voice)
VOWELS = {
    "a": (730, 1090, 2440),   # "father"
    "e": (530, 1840, 2480),   # "bed"
    "i": (270, 2290, 3010),   # "see"
    "o": (570, 840, 2410),    # "go"
    "u": (300, 870, 2240),    # "you"
    "@": (500, 1500, 2500),   # schwa
}
#: letter groups -> a vowel or a glide between two
VOWEL_GROUPS = [
    ("ee", "i"), ("ea", "i"), ("ie", "i"), ("oo", "u"), ("ou", "au"), ("ow", "au"),
    ("ai", "ei"), ("ay", "ei"), ("oi", "oi"), ("oy", "oi"), ("ue", "u"), ("ey", "ei"),
    ("a", "a"), ("e", "e"), ("i", "i"), ("o", "o"), ("u", "u"), ("y", "i"),
]
#: consonant -> (kind, params); noise bands in Hz
CONSONANTS = {
    "s": ("fric", (4500, 9500, 0.55)), "z": ("fric", (4000, 9000, 0.45)),
    "c": ("fric", (4500, 9500, 0.5)), "x": ("fric", (4000, 9000, 0.5)),
    "sh": ("fric", (2000, 6000, 0.6)), "ch": ("fric", (2000, 6500, 0.6)),
    "j": ("fric", (2000, 6000, 0.5)), "f": ("fric", (1500, 8000, 0.25)),
    "v": ("fric", (1500, 7000, 0.2)), "th": ("fric", (1500, 8000, 0.2)),
    "h": ("asp", (0.35,)),
    "p": ("stop", (500, 2000)), "b": ("stop", (300, 1500)),
    "t": ("stop", (3000, 6500)), "d": ("stop", (2500, 5000)),
    "k": ("stop", (1500, 3500)), "g": ("stop", (1200, 3000)), "q": ("stop", (1500, 3500)),
    "m": ("nasal", (250, 1100, 2300)), "n": ("nasal", (250, 1500, 2500)),
    "ng": ("nasal", (250, 2000, 2700)),
    "l": ("glide", (360, 1300, 2800)), "r": ("glide", (420, 1300, 1600)),
    "w": ("glide", (300, 610, 2200)), "y": ("glide", (270, 2200, 3000)),
}


def split_syllables(text: str) -> List[str]:
    """Words split on spaces; a hyphen splits a word further: "bo-dy"."""
    out = []
    for word in re.split(r"\s+", text.strip().lower()):
        for syl in word.split("-"):
            syl = re.sub(r"[^a-z]", "", syl)
            if syl:
                out.append(syl)
    return out


def parse_syllable(syl: str) -> Tuple[List[str], str, List[str]]:
    """(onset consonants, vowel spec, coda consonants) of one syllable."""
    i, onset = 0, []
    def take_cons(j):
        for k in ("sh", "ch", "th", "ng"):
            if syl.startswith(k, j):
                return k, j + 2
        return syl[j], j + 1
    def vowel_at(j):
        for grp, spec in VOWEL_GROUPS:
            if syl.startswith(grp, j) and not (grp == "y" and j == 0 and len(syl) > 1):
                return grp, spec
        return None, None
    while i < len(syl) and vowel_at(i)[0] is None:
        c, i = take_cons(i)
        onset.append(c)
    vowel = "@"
    if i < len(syl):
        grp, vowel = vowel_at(i)
        i += len(grp)
        # a trailing silent e ("time", "make") is not a second vowel
    coda = []
    while i < len(syl):
        grp, spec = vowel_at(i)
        if grp is not None:
            i += len(grp)
            continue
        c, i = take_cons(i)
        coda.append(c)
    return [c for c in onset if c in CONSONANTS], vowel, [c for c in coda if c in CONSONANTS]


def _formant_env(freqs, formants, bws=(90.0, 110.0, 170.0), gains=(1.0, 0.6, 0.35)):
    env = np.zeros_like(freqs, dtype=float)
    for F, bw, g in zip(formants, bws, gains):
        env += g / (1.0 + ((freqs - F) / bw) ** 2)
    return env


def _voiced(n, f_start, f_end, phase0, f0=F0, amp=1.0):
    """n samples of buzz whose formants glide from f_start to f_end."""
    if n <= 0:
        return np.zeros(0), phase0
    t = np.arange(n) / SR
    x = np.linspace(0.0, 1.0, n)
    nh = int(7800 // f0)
    out = np.zeros(n)
    for k in range(1, nh + 1):
        fk = k * f0
        # formant positions interpolated over the segment, evaluated at fk
        fm = [a + (b - a) * x for a, b in zip(f_start, f_end)]
        a_k = sum(g / (1.0 + ((fk - F) / bw) ** 2)
                  for F, bw, g in zip(fm, (90.0, 110.0, 170.0), (1.0, 0.6, 0.35)))
        out += a_k * np.sin(2 * math.pi * fk * t + k * phase0) / math.sqrt(k)
    return amp * out / 3.0, phase0 + 2 * math.pi * f0 * n / SR


def _band_noise(n, lo, hi, rng):
    if n <= 0:
        return np.zeros(0)
    w = rng.standard_normal(n)
    spec = np.fft.rfft(w)
    f = np.fft.rfftfreq(n, 1.0 / SR)
    spec[(f < lo) | (f > hi)] = 0
    y = np.fft.irfft(spec, n)
    return y / (np.max(np.abs(y)) + 1e-9)


def _env(n, attack=0.01, release=0.02):
    e = np.ones(n)
    a, r = min(n // 2, int(attack * SR)), min(n // 2, int(release * SR))
    if a:
        e[:a] = np.linspace(0, 1, a)
    if r:
        e[-r:] = np.linspace(1, 0, r)
    return e


def render_syllable(syl: str, seconds: float, rng, phase=0.0) -> Tuple[np.ndarray, float]:
    """One syllable lasting `seconds` (consonants take their share of it)."""
    onset, vowel, coda = parse_syllable(syl)
    n_total = max(1, int(seconds * SR))
    parts = []
    targets = [VOWELS[vowel[0]], VOWELS[vowel[-1]]] if vowel in VOWELS or len(vowel) <= 1 \
        else [VOWELS[vowel[0]], VOWELS[vowel[1]]]
    v_start, v_end = targets
    budget = n_total
    def cons_len(c):
        kind = CONSONANTS[c][0]
        return int({"fric": 0.07, "asp": 0.05, "stop": 0.025, "nasal": 0.06, "glide": 0.05}[kind] * SR)
    # cap consonants at 45% of the syllable
    cons = [cons_len(c) for c in onset + coda]
    scale = min(1.0, 0.45 * n_total / max(1, sum(cons)))
    for c in onset:
        k = max(1, int(cons_len(c) * scale)); budget -= k
        parts.append(_consonant(c, k, v_start, rng))
    coda_parts = []
    for c in coda:
        k = max(1, int(cons_len(c) * scale)); budget -= k
        coda_parts.append(_consonant(c, k, v_end, rng))
    vow, phase = _voiced(max(1, budget), v_start, v_end, phase)
    parts.append(vow * _env(len(vow), 0.008, 0.015 if coda else 0.03))
    parts.extend(coda_parts)
    y = np.concatenate(parts)[:n_total]
    if len(y) < n_total:
        y = np.pad(y, (0, n_total - len(y)))
    return y, phase


def _consonant(c, n, vowel_formants, rng):
    kind, p = CONSONANTS[c]
    if kind == "fric":
        lo, hi, g = p
        return g * _band_noise(n, lo, hi, rng) * _env(n, 0.01, 0.01)
    if kind == "asp":
        noise = _band_noise(n, 300, 7000, rng)
        return p[0] * noise * _env(n, 0.005, 0.005)
    if kind == "stop":
        lo, hi = p
        y = np.zeros(n)
        gap = n // 3
        burst = _band_noise(n - gap, lo, hi, rng) * np.exp(-np.linspace(0, 6, n - gap))
        y[gap:] = 0.8 * burst
        return y
    # nasal and glide: voiced, formants moving towards the vowel
    v, _ = _voiced(n, p, vowel_formants if kind == "glide" else p, 0.0)
    return (0.5 if kind == "nasal" else 0.8) * v * _env(n, 0.005, 0.0)


def render_voice(syllables: Sequence[str], starts_s: Sequence[float], lengths_s: Sequence[float],
                 seed: int = 7) -> np.ndarray:
    """Mono float audio: syllable i starts at starts_s[i] (seconds from the
    file's start) and lasts lengths_s[i]."""
    if not (len(syllables) == len(starts_s) == len(lengths_s)):
        raise ValueError("syllables, starts and lengths must have the same count")
    rng = np.random.default_rng(seed)
    total = max((s + l for s, l in zip(starts_s, lengths_s)), default=0.0) + 0.1
    out = np.zeros(int(total * SR) + 1)
    phase = 0.0
    for syl, s, l in zip(syllables, starts_s, lengths_s):
        y, phase = render_syllable(syl, l, rng, phase)
        i = int(round(s * SR))
        out[i:i + len(y)] += y[:len(out) - i]
    peak = np.max(np.abs(out)) or 1.0
    return out * (0.7 / peak)  # about -3 dBFS


def write_wav(path: str, audio: np.ndarray, sr: int = SR) -> str:
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    pcm = np.clip(audio, -1.0, 1.0)
    ints = (pcm * (2 ** 23 - 1)).astype("<i4")
    raw = b"".join(int(v).to_bytes(4, "little", signed=True)[:3] for v in ints) \
        if len(ints) < 2000 else _pack24(ints)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(3)
        w.setframerate(sr)
        w.writeframes(raw)
    return path


def _pack24(ints):
    b = ints.astype("<i4").view(np.uint8).reshape(-1, 4)[:, :3]
    return b.tobytes()


def plan_syllables(syllables: Sequence[str], start_beat: float,
                   rhythm: Optional[Sequence[float]] = None,
                   notes: Optional[Sequence[Tuple[float, float]]] = None,
                   gate: float = 0.9) -> List[Tuple[str, float, float]]:
    """(syllable, start_beat, length_beats) for each syllable: one per note
    of `notes` (start, length in beats; extra syllables are dropped, extra
    notes reuse the last syllable), or laid end to end by `rhythm` (beats per
    syllable, cycled), or one beat each."""
    out = []
    if notes:
        notes = sorted(notes)
        for i, (s, l) in enumerate(notes):
            syl = syllables[i] if i < len(syllables) else syllables[-1]
            out.append((syl, s, l * gate))
        return out
    rhythm = list(rhythm or [1.0])
    pos = start_beat
    for i, syl in enumerate(syllables):
        l = rhythm[i % len(rhythm)]
        out.append((syl, pos, l * gate))
        pos += l
    return out
