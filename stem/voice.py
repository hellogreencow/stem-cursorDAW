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


def write_wav_stereo(path: str, audio: np.ndarray, sr: int = SR) -> str:
    """(n, 2) float audio -> a stereo 24-bit WAV."""
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    pcm = np.clip(np.asarray(audio, dtype=float), -1.0, 1.0)
    ints = (pcm.reshape(-1) * (2 ** 23 - 1)).astype("<i4")
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(3)
        w.setframerate(sr)
        w.writeframes(_pack24(ints))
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


# ---------------------------------------------------------------- vocal chops
#
# The robot voice above buzzes at one pitch because a vocoder supplies the
# melody. A vocal chop is the opposite: the voice itself sings the hook, in
# short pitched syllables with scoops and falls (the pitched, chopped vocal
# lead of moombahton and Major Lazer / Jack U style drops). Same formant
# synthesizer, but the buzz follows a pitch curve, the formants are scaled
# for a higher voice, a little breath rides on top, and the result is
# doubled into a wide stereo pair.

#: formant scale per voice: female formants sit ~15-20 % above male ones
VOICE_FORMANTS = {"female": 1.17, "male": 1.0, "child": 1.3}


def midi_hz(p: float) -> float:
    return 440.0 * 2 ** ((p - 69) / 12.0)


def _schroeder(k: int, n: int = 64) -> float:
    """Schroeder phase of harmonic k: spreads the harmonics' peaks over the
    period, so the wave is not one sharp pulse per cycle (the 'buzz' of a
    phase-aligned harmonic stack). Fixed per k, so it is continuous across
    segments."""
    return math.pi * k * (k - 1) / n


def _air_shaped_noise(n, formants, scale, rng):
    """Breath: white noise shaped by the vowel's formants (a whisper of the
    same vowel) plus a soft air band from 5 kHz up, the part of a real
    voice that is noise rather than harmonics."""
    if n <= 0:
        return np.zeros(0)
    w = rng.standard_normal(n)
    spec = np.fft.rfft(w)
    f = np.fft.rfftfreq(n, 1.0 / SR)
    shape = _formant_env(f, [scale * F for F in formants],
                         bws=(130.0 * scale, 160.0 * scale, 260.0 * scale))
    air = 1.2 / (1.0 + (5000.0 / np.maximum(f, 1.0)) ** 4) / (1.0 + (f / 13000.0) ** 6)
    spec *= shape + air
    spec[f < 150] = 0
    y = np.fft.irfft(spec, n)
    return y / (np.sqrt(np.mean(y ** 2)) + 1e-12)


def _voiced_curve(f0: np.ndarray, f_start, f_end, phase0: float, scale: float,
                  rng, breath: float = 0.06, tone: str = "soft") -> Tuple[np.ndarray, float]:
    """Buzz following the pitch curve f0 (Hz per sample), formants gliding
    from f_start to f_end (scaled by `scale`), plus formant-shaped breath.

    tone "soft" (the default since 2026-10-24) is a gentler source: the
    harmonics fall 6 dB per octave (a glottal pulse with lip radiation,
    instead of 3 dB), roll off above 6 kHz, carry Schroeder phases instead
    of all peaking together, and shimmer by about 2 %; the breath is the
    vowel whispered plus air above 5 kHz. Measured on a chop hook: spectral
    flatness from 2 to 8 kHz went from 0.056 to the value in LIVE_ARDOUR.md,
    with the energy above 3 kHz kept (see LIVE_ARDOUR.md). tone "buzz" is the
    original source."""
    n = len(f0)
    if n <= 0:
        return np.zeros(0), phase0
    x = np.linspace(0.0, 1.0, n)
    fm = [scale * (a + (b - a) * x) for a, b in zip(f_start, f_end)]
    base = phase0 + np.cumsum(2 * math.pi * f0 / SR)
    nh = int(9000 // max(60.0, float(np.min(f0))))
    soft = tone != "buzz"
    out = np.zeros(n)
    for k in range(1, nh + 1):
        fk = k * f0
        a_k = sum(g / (1.0 + ((fk - F) / (bw * scale)) ** 2)
                  for F, bw, g in zip(fm, (90.0, 110.0, 170.0), (1.0, 0.6, 0.35)))
        a_k = np.where(fk < 0.45 * SR, a_k, 0.0)       # nothing above Nyquist
        if soft:
            a_k = a_k / (1.0 + (fk / 6000.0) ** 4)
            out += a_k * np.sin(k * base + _schroeder(k)) * (1.6 / k)
        else:
            out += a_k * np.sin(k * base) / math.sqrt(k)
    out /= 3.0
    if soft and n > 64:
        # shimmer: a slow ~2 % wobble of the level, as a real voice has
        lp = np.convolve(rng.standard_normal(n), np.ones(441) / 441.0, mode="same")
        out *= 1.0 + 0.02 * lp / (np.std(lp) + 1e-12)
    if breath > 0:
        if soft:
            mid = [(a + b) / 2.0 for a, b in zip(f_start, f_end)]
            noise = _air_shaped_noise(n, mid, scale, rng)
            lvl = np.sqrt(np.mean(out ** 2)) + 1e-12
            env = 0.35 + 0.65 * np.abs(out) / (np.max(np.abs(out)) + 1e-9)
            out += breath * 3.5 * lvl * noise * env
        else:
            noise = _band_noise(n, 1200 * scale, 9000, rng)
            out += breath * noise * (0.3 + 0.7 * np.abs(out) / (np.max(np.abs(out)) + 1e-9))
    return out, float(base[-1])


def pitch_curve(n: int, pitch: float, scoop: float = 1.5, bend: float = 0.0,
                vibrato_cents: float = 18.0, rng=None) -> np.ndarray:
    """f0 in Hz per sample for one sung note: a scoop up from `scoop`
    semitones below over the first 45 ms, the held pitch with a delayed
    vibrato on notes longer than 0.3 s, and `bend` semitones (a fall when
    negative, a flip up when positive) over the last 35 % of the note."""
    t = np.arange(n) / SR
    semis = np.full(n, float(pitch))
    if scoop:
        ks = min(n, int(0.045 * SR))
        semis[:ks] -= scoop * (1 - np.linspace(0, 1, ks)) ** 2
    if bend:
        kb = int(n * 0.35)
        if kb > 0:
            semis[n - kb:] += bend * np.linspace(0, 1, kb) ** 1.6
    if n / SR > 0.3 and vibrato_cents:
        depth = np.clip((t - 0.18) / 0.15, 0, 1) * vibrato_cents / 100.0
        semis += depth * np.sin(2 * math.pi * 5.6 * t)
    if rng is not None:
        semis += 0.04 * np.cumsum(rng.standard_normal(n)) / math.sqrt(n)   # tiny drift
    return 440.0 * 2 ** ((semis - 69) / 12.0)


def render_sung_syllable(syl: str, seconds: float, pitch: float, rng, phase=0.0,
                         scale: float = 1.17, scoop: float = 1.5, bend: float = 0.0,
                         breath: float = 0.06, detune_cents: float = 0.0, tone: str = "soft"):
    """One sung, pitched syllable lasting `seconds`; consonants keep their
    noise, the vowel (and voiced consonants) follow the pitch curve."""
    onset, vowel, coda = parse_syllable(syl)
    n_total = max(1, int(seconds * SR))
    v_start, v_end = ([VOWELS[vowel[0]], VOWELS[vowel[-1]]] if len(vowel) <= 1 or vowel in VOWELS
                      else [VOWELS[vowel[0]], VOWELS[vowel[1]]])
    def cons_len(c):
        kind = CONSONANTS[c][0]
        return int({"fric": 0.05, "asp": 0.035, "stop": 0.018, "nasal": 0.04,
                    "glide": 0.04}[kind] * SR)
    cons = [cons_len(c) for c in onset + coda]
    sc = min(1.0, 0.35 * n_total / max(1, sum(cons)))
    lens_on = [max(1, int(cons_len(c) * sc)) for c in onset]
    lens_co = [max(1, int(cons_len(c) * sc)) for c in coda]
    n_v = max(1, n_total - sum(lens_on) - sum(lens_co))
    f0_all = pitch_curve(n_total, pitch + detune_cents / 100.0, scoop, bend, rng=rng)
    parts, pos = [], 0
    for c, k in zip(onset, lens_on):
        kind, prm = CONSONANTS[c]
        if kind in ("nasal", "glide"):
            seg, phase = _voiced_curve(f0_all[pos:pos + k], prm,
                                       v_start if kind == "glide" else prm, phase, scale, rng, 0.0,
                                       tone)
            seg = (0.5 if kind == "nasal" else 0.8) * seg * _env(k, 0.004, 0.0)
        else:
            seg = _consonant(c, k, v_start, rng) * 0.8
        parts.append(seg)
        pos += k
    vow, phase = _voiced_curve(f0_all[pos:pos + n_v], v_start, v_end, phase, scale, rng, breath,
                               tone)
    parts.append(vow * _env(len(vow), 0.005, 0.012 if coda else 0.02))
    pos += n_v
    for c, k in zip(coda, lens_co):
        kind, prm = CONSONANTS[c]
        if kind in ("nasal", "glide"):
            seg, phase = _voiced_curve(f0_all[pos:pos + k], prm, prm, phase, scale, rng, 0.0, tone)
            seg = 0.5 * seg * _env(k, 0.0, 0.01)
        else:
            seg = _consonant(c, k, v_end, rng) * 0.7
        parts.append(seg)
        pos += k
    y = np.concatenate(parts)[:n_total]
    if len(y) < n_total:
        y = np.pad(y, (0, n_total - len(y)))
    return y, phase


def render_vocal_chop(events: Sequence[dict], voice: str = "female", layers: int = 2,
                      scoop: float = 1.5, breath: float = 0.06, width: float = 0.8,
                      seed: int = 11, tone: str = "soft") -> np.ndarray:
    """Stereo (n, 2) float audio of sung syllables. events: dicts with
    syllable, start_s, seconds, pitch (MIDI, may be fractional), optional
    bend (semitones over the note's tail). layers: 1 = one dry voice
    (centre); 2 = a double, one voice a few cents sharp and slightly left,
    the other flat and right (the wide chop lead); 3-6 = a stack of voices
    with different formants and timing (a shout or a crowd "hey"). tone:
    "soft" (default) or "buzz" (the original, harsher source)."""
    if not events:
        raise ValueError("no events to sing")
    scale0 = VOICE_FORMANTS.get(voice)
    if scale0 is None:
        raise ValueError(f"voice is one of {', '.join(VOICE_FORMANTS)}")
    if tone not in ("soft", "buzz"):
        raise ValueError("tone is soft or buzz")
    layers = max(1, min(6, int(layers)))
    total = max(e["start_s"] + e["seconds"] for e in events) + 0.15
    out = np.zeros((int(total * SR) + 1, 2))
    for li in range(layers):
        rng = np.random.default_rng(seed + 101 * li)
        if layers == 1:
            det, pan, delay, scale = 0.0, 0.0, 0.0, scale0
        else:
            side = -1 if li % 2 == 0 else 1
            det = side * (7.0 + 5.0 * (li // 2))
            pan = side * width * (0.6 + 0.4 * ((li // 2) / max(1, (layers - 1) // 2)))
            delay = 0.0 if li < 2 else rng.uniform(0.004, 0.022)
            scale = scale0 * (1.0 if li < 2 else rng.uniform(0.9, 1.12))
        gl, gr = math.cos((pan + 1) * math.pi / 4), math.sin((pan + 1) * math.pi / 4)
        phase = 0.0
        for e in events:
            y, phase = render_sung_syllable(e["syllable"], e["seconds"], e["pitch"], rng, phase,
                                            scale=scale, scoop=scoop, bend=e.get("bend", 0.0),
                                            breath=breath, detune_cents=det, tone=tone)
            i = int(round((e["start_s"] + delay) * SR))
            m = min(len(y), len(out) - i)
            out[i:i + m, 0] += gl * y[:m]
            out[i:i + m, 1] += gr * y[:m]
    peak = float(np.max(np.abs(out))) or 1.0
    return out * (0.7 / peak)


def plan_chop(syllables: Sequence[str], notes: Sequence[Tuple[float, float, float]],
              gate: float = 0.85, fall: float = -2.0, rest_beats: float = 0.5,
              bends: Optional[dict] = None) -> List[dict]:
    """Sung events (beats) for a melody: notes are (start, length, pitch).
    One syllable per note, cycling through the syllables; notes are gated
    short (the chop); a note followed by a rest of `rest_beats` or more
    (or the last note) falls by `fall` semitones; `bends` maps a note index
    to its own bend."""
    notes = sorted(notes)
    if not syllables:
        raise ValueError("no syllables")
    out = []
    for i, (s, l, p) in enumerate(notes):
        nxt = notes[i + 1][0] if i + 1 < len(notes) else None
        bend = fall if (nxt is None or nxt - (s + l) >= rest_beats - 1e-9) else 0.0
        if bends and i in bends:
            bend = bends[i]
        out.append({"syllable": syllables[i % len(syllables)], "beat": s,
                    "beats": max(0.06, l * gate), "pitch": p, "bend": bend})
    return out
