"""Synthetic voice memos with known ground truth, for testing hum-to-MIDI
without a person: a hummed melody (glottal pulses through 'mm/oo'
formants, vibrato, a scoop into each note, timing jitter, breath noise)
and a beatbox (a 'b' kick, a 'pf' snare, a 'ts' hat). Clearly synthetic;
real memos are what hum.analyze is for.
"""
from __future__ import annotations

import math

import numpy as np
from scipy import signal

SR = 44100

# G minor hook, 4 bars (beat, length, midi); G3 = 55
HOOK = [(0, 1, 55), (1, 0.5, 58), (1.5, 0.5, 60), (2, 1.5, 62),
        (4, 0.5, 60), (4.5, 0.5, 58), (5, 1, 57), (6, 1.5, 55),
        (8, 1, 55), (9, 0.5, 58), (9.5, 0.5, 60), (10, 1, 62), (11, 1, 65),
        (12, 0.5, 62), (12.5, 0.5, 60), (13, 1, 58), (14, 1.75, 55)]
# two bars of beatbox (beat, part)
BEATBOX = [(0, "kick"), (0.5, "hat"), (1, "snare"), (1.5, "hat"), (2, "kick"), (2.75, "kick"),
           (3, "snare"), (3.5, "hat"),
           (4, "kick"), (4.5, "hat"), (5, "snare"), (5.5, "hat"), (6, "kick"), (6.75, "kick"),
           (7, "snare"), (7.5, "hat"), (7.75, "hat")]


def _formants(x, sr, formants=((280, 70), (900, 120), (2300, 200)), gains=(1.0, 0.35, 0.12)):
    y = np.zeros_like(x)
    for (f, bw), g in zip(formants, gains):
        r = math.exp(-math.pi * bw / sr)
        th = 2 * math.pi * f / sr
        b, a = [1 - r], [1, -2 * r * math.cos(th), r * r]
        y += g * signal.lfilter(b, a, x)
    return y


def hum(bpm=118.0, notes=HOOK, sr=SR, seed=1, lead_in=0.6, jitter_s=0.015, vibrato_cents=30.0,
        scoop_cents=80.0):
    """(audio, truth) where truth is [(onset_s, offset_s, midi)]."""
    rng = np.random.default_rng(seed)
    spb = 60.0 / bpm
    total = lead_in + (max(b + l for b, l, _ in notes)) * spb + 0.8
    n = int(total * sr)
    f = np.zeros(n)
    amp = np.zeros(n)
    truth = []
    for b, l, m in notes:
        on = lead_in + b * spb + rng.normal(0, jitter_s)
        off = on + l * spb * 0.9 + rng.normal(0, jitter_s)
        i, j = int(on * sr), int(off * sr)
        t = np.arange(j - i) / sr
        cents = -scoop_cents * np.exp(-t / 0.035)                       # scoop up into the note
        cents += vibrato_cents * np.sin(2 * math.pi * 5.5 * t) * np.clip((t - 0.15) / 0.2, 0, 1)
        cents += rng.normal(0, 4)                                      # a slightly off-pitch singer
        f[i:j] = 440 * 2 ** ((m - 69 + cents / 100) / 12)
        env = np.minimum(1, t / 0.03) * np.minimum(1, (t[-1] - t) / 0.05 + 1e-3)
        amp[i:j] = np.maximum(amp[i:j], env * (0.8 + 0.2 * rng.random()))
        truth.append((on, off, m))
    # glottal pulse train following f (phase accumulation), harmonics rolling off
    ph = 2 * math.pi * np.cumsum(f) / sr
    src = sum(np.sin(k * ph) / k ** 1.3 for k in range(1, 25))
    y = _formants(src * amp, sr)
    y += 0.003 * rng.standard_normal(n) * (0.3 + amp)                  # breath and room
    y = y / np.max(np.abs(y)) * 0.8
    return y, truth


def beatbox(bpm=118.0, hits=BEATBOX, sr=SR, seed=2, lead_in=0.5, jitter_s=0.012):
    """(audio, truth) where truth is [(onset_s, part)]."""
    rng = np.random.default_rng(seed)
    spb = 60.0 / bpm
    total = lead_in + (max(b for b, _ in hits) + 1) * spb + 0.5
    y = np.zeros(int(total * sr))
    truth = []
    for b, part in hits:
        on = lead_in + b * spb + rng.normal(0, jitter_s)
        i = int(on * sr)
        if part == "kick":                       # 'b': a lip burst with a falling thump
            L = int(0.13 * sr); t = np.arange(L) / sr
            ph = 2 * math.pi * np.cumsum(55 + 140 * np.exp(-t / 0.02)) / sr
            s = np.sin(ph) * np.exp(-t / 0.04) + 0.15 * rng.standard_normal(L) * np.exp(-t / 0.004)
        elif part == "snare":                    # 'pf': a noisy burst with a little body
            L = int(0.12 * sr); t = np.arange(L) / sr
            nz = signal.sosfilt(signal.butter(2, [900, 6000], "band", fs=sr, output="sos"), rng.standard_normal(L))
            s = 0.8 * nz * np.exp(-t / 0.035) + 0.3 * np.sin(2 * math.pi * 190 * t) * np.exp(-t / 0.02)
        else:                                    # 'ts': a short hiss
            L = int(0.05 * sr); t = np.arange(L) / sr
            s = 0.6 * signal.sosfilt(signal.butter(4, 6000, "high", fs=sr, output="sos"),
                                     rng.standard_normal(L)) * np.exp(-t / 0.012)
        s *= 0.7 + 0.3 * rng.random()
        y[i:i + L] += s[: max(0, min(L, y.size - i))]
        truth.append((on, part))
    y += 0.002 * rng.standard_normal(y.size)
    return y / np.max(np.abs(y)) * 0.8, truth


def write(path, y, sr=SR):
    """WAV, or through ffmpeg for .m4a / .caf / .mp3 (as an iPhone would)."""
    import os
    import subprocess
    import tempfile
    from scipy.io import wavfile
    if str(path).endswith(".wav"):
        wavfile.write(path, sr, (y * 32767).astype(np.int16))
        return path
    with tempfile.TemporaryDirectory() as d:
        w = os.path.join(d, "x.wav")
        wavfile.write(w, sr, (y * 32767).astype(np.int16))
        args = ["ffmpeg", "-v", "error", "-y", "-i", w]
        if str(path).endswith(".m4a"):
            args += ["-c:a", "aac", "-b:a", "64k"]
        subprocess.run(args + [str(path)], check=True, timeout=60)
    return path


# sung percussion: "cha" (a 'ch' hiss into a short 'a') and "pon" (a 'p'
# click into a round 'o' closing on 'n'), the pons sung on pitches
VOCAL = [(0, "pon", 48), (0.5, "pon", 48), (1, "cha", None), (1.25, "cha", None), (1.5, "cha", None),
         (2, "cha", None), (2.5, "pon", 51), (3, "pon", 53), (3.5, "pon", 48),
         (4, "cha", None), (4.5, "cha", None), (4.75, "cha", None), (5, "pon", 48), (6, "pon", 55),
         (6.5, "pon", 53), (7, "cha", None), (7.5, "cha", None)]


def vocal_perc(bpm=95.0, hits=VOCAL, sr=SR, seed=3, lead_in=0.4, jitter_s=0.012, pitched=True):
    """(audio, truth) where truth is [(onset_s, part, midi or None)];
    pitched=False whispers the pons (no pitch to find)."""
    rng = np.random.default_rng(seed)
    spb = 60.0 / bpm
    total = lead_in + (max(b for b, _, _ in hits) + 1.5) * spb
    y = np.zeros(int(total * sr))
    truth = []
    for b, part, m in hits:
        on = lead_in + b * spb + rng.normal(0, jitter_s)
        i = int(on * sr)
        if part == "cha":
            Lf = int(0.05 * sr); tf = np.arange(Lf) / sr
            fr = signal.sosfilt(signal.butter(4, [3000, 8000], "band", fs=sr, output="sos"),
                                rng.standard_normal(Lf)) * np.minimum(1, tf / 0.004) * 0.9
            Lv = int(0.11 * sr); tv = np.arange(Lv) / sr
            ph = 2 * math.pi * np.cumsum(np.full(Lv, 140 + 20 * rng.random())) / sr
            src = sum(np.sin(k * ph) / k ** 1.3 for k in range(1, 20))
            v = _formants(src, sr, ((750, 90), (1250, 120), (2600, 200)), (0.5, 0.4, 0.1))
            v = v / (np.max(np.abs(v)) + 1e-9) * 0.35 * np.minimum(1, tv / 0.01) * np.exp(-tv / 0.06)
            s = np.concatenate([fr, v])
            pitch = None
        else:
            f = 440 * 2 ** (((m if (pitched and m) else 50) - 69) / 12)
            L = int(0.22 * sr); t = np.arange(L) / sr
            ph = 2 * math.pi * np.cumsum(np.full(L, f)) / sr
            if pitched and m:
                src = sum(np.sin(k * ph) / k ** 1.5 for k in range(1, 20))
            else:                                 # whispered, as on a quiet voice memo
                src = rng.standard_normal(L)
            fm = ((450, 80), (800, 100), (2400, 250)) if (pitched and m) else ((450, 300), (800, 300), (2400, 400))
            v = _formants(src, sr, fm, (1.0, 0.4, 0.05))
            v = v / (np.max(np.abs(v)) + 1e-9) * np.minimum(1, t / 0.006) * np.exp(-t / 0.12)
            v[:int(0.004 * sr)] += 0.4 * rng.standard_normal(int(0.004 * sr))     # the 'p'
            s = 0.8 * v
            pitch = m if pitched else None
        s = s * (0.7 + 0.3 * rng.random())
        L = s.size
        y[i:i + L] += s[: max(0, min(L, y.size - i))]
        truth.append((on, part, pitch))
    y += 0.002 * rng.standard_normal(y.size)
    return y / np.max(np.abs(y)) * 0.8, truth
