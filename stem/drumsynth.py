"""Stem's synthesized house drums (2026-11-04).

Oli on the hit: "your song sounds like shit". The kit under it was Hydrogen's
free ElectricEmpire/HardElectro samples: dull, dated, quiet transients. These
are designed from first principles and written as WAVs that drumkv1 plays
(the "Stem Punch House Kit", stem/kits.py), so they are Stem's own, no
licence question:

- kick: a sine whose pitch falls from ~230 Hz to the tuned fundamental in
  ~30 ms (the "punch"), a 1.1 kHz knock and a 3-9 kHz click for the
  transient (what you hear on a phone), a held body then a ~170 ms decay,
  soft-clipped for harmonics so the low end reads on small speakers
- clap: three short noise bursts 10-11 ms apart (several hands) then the
  main burst with a ~110 ms tail and a dark room tail (~300 ms), band-passed
  around 1-1.8 kHz
- hats: an 808-style cluster of six square waves plus noise, high-passed
  above 7 kHz; closed ~40 ms, open ~300 ms
- snare: a tuned 190 Hz body plus a bright noise burst (fills, rolls)

measure(x) returns the numbers LIVE_ARDOUR.md quotes: crest factor (peak
over RMS in the first 100 ms), attack (ms to 90 % of the peak) and the
share of energy below 120 Hz.
"""
import math

import numpy as np

SR = 48000
#: 808 hat oscillator frequencies (Hz), the classic six-square cluster
HAT_OSC = (205.3, 304.4, 369.6, 522.7, 540.0, 800.0)


def _t(seconds, sr=SR):
    return np.arange(int(sr * seconds)) / sr


def band(x, lo=None, hi=None, sr=SR):
    """Zero-phase brick-ish band-pass by FFT with 1/6-octave cosine edges."""
    n = len(x)
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(n, 1 / sr)
    g = np.ones_like(f)
    if lo:
        g *= np.clip((np.log2(np.maximum(f, 1e-3) / lo) + 1 / 6) * 3, 0, 1)
    if hi:
        g *= np.clip((np.log2(hi / np.maximum(f, 1e-3)) + 1 / 6) * 3, 0, 1)
    return np.fft.irfft(X * g, n)


def _norm(y, peak_db=-0.5):
    p = np.max(np.abs(y)) + 1e-12
    return y / p * 10 ** (peak_db / 20)


def kick(f_end=51.9, f_start=230.0, sweep=0.030, hold=0.035, decay=0.16, seconds=0.5,
         knock=0.35, click=0.3, drive=1.4, seed=1):
    """A modern house kick tuned to f_end (default Ab1, the III of F minor)."""
    rng = np.random.default_rng(seed)
    t = _t(seconds)
    f = f_end + (f_start - f_end) * np.exp(-t / sweep)
    ph = 2 * np.pi * np.cumsum(f) / SR
    amp = np.where(t < hold, 1.0, np.exp(-(t - hold) / decay))
    amp *= 1 - np.exp(-t / 0.0004)
    body = np.sin(ph) * amp
    kn = np.sin(2 * np.pi * 1100 * t) * np.exp(-t / 0.006) * knock
    cl = band(rng.uniform(-1, 1, len(t)), 3000, 9000) * np.exp(-t / 0.0025)
    cl = cl / (np.max(np.abs(cl)) + 1e-12) * click
    y = np.tanh(drive * (body + kn + cl)) / np.tanh(drive)
    y *= np.minimum(1.0, (seconds - t) / 0.03)          # no click at the end
    return _norm(y)


def clap(seed=2, tail=0.11, room=0.30, center=1350.0, seconds=0.6):
    rng = np.random.default_rng(seed)
    t = _t(seconds)
    noise = band(rng.uniform(-1, 1, len(t)), center / 1.6, center * 2.6)
    env = np.zeros_like(t)
    for k, d in enumerate((0.0, 0.010, 0.021)):           # three hands
        on = t >= d
        env += on * np.exp(-np.maximum(t - d, 0) / 0.0045) * (0.75 + 0.1 * k)
    d = 0.031                                             # the main burst
    on = t >= d
    env += on * np.exp(-np.maximum(t - d, 0) / tail)
    y = noise * env
    rnoise = band(rng.uniform(-1, 1, len(t)), 500, 4500)
    renv = (t >= d) * (1 - np.exp(-np.maximum(t - d, 0) / 0.02)) * np.exp(-np.maximum(t - d, 0) / room)
    y = y + 0.22 * rnoise * renv
    y *= np.minimum(1.0, (seconds - t) / 0.05)
    return _norm(np.tanh(1.3 * y / (np.max(np.abs(y)) + 1e-12)), -1.0)


def hat(open_=False, seed=3):
    rng = np.random.default_rng(seed)
    seconds = 0.45 if open_ else 0.12
    t = _t(seconds)
    sq = sum(np.sign(np.sin(2 * np.pi * f * t + k)) for k, f in enumerate(HAT_OSC))
    y = 0.6 * sq / len(HAT_OSC) + 0.5 * rng.uniform(-1, 1, len(t))
    y = band(y, 7000, 16000)
    dec = 0.30 if open_ else 0.038
    y *= np.exp(-t / dec) * (1 - np.exp(-t / 0.0006))
    y *= np.minimum(1.0, (seconds - t) / 0.02)
    return _norm(y, -3.0)


def snare(seed=4, f0=190.0):
    rng = np.random.default_rng(seed)
    t = _t(0.35)
    body = np.sin(2 * np.pi * f0 * (1 + 0.5 * np.exp(-t / 0.01)) * t) * np.exp(-t / 0.06)
    nz = band(rng.uniform(-1, 1, len(t)), 1800, 11000) * np.exp(-t / 0.09)
    y = 0.8 * body + 0.7 * nz
    y *= np.minimum(1.0, (0.35 - t) / 0.03)
    return _norm(np.tanh(1.5 * y), -1.0)


#: (2026-11-10) the warm palette's kick (Stem Deep Round Kit): centred on
#: 52 Hz but short, so the fundamental does not sustain a note
#: (2026-11-10, live) a first take (hold 12 ms, decay 70 ms, knock 0.18,
#: click 0.2) had 3.9 dB less energy under 120 Hz than the dark kick and 1.8
#: dB more at 0.8-4 kHz: auto_mix and the drive raised the drums to make up
#: the low end and the drop measured +5 to +8 dB over the reference at
#: 0.8-4 kHz (Drums made 99% of it in a solo render). This one holds longer
#: and falls faster (same ~205 ms ring), with half the knock and less click.
DEEP_KICK = dict(f_end=52.0, f_start=180.0, sweep=0.012, hold=0.045, decay=0.055, seconds=0.35,
                 knock=0.08, click=0.12, drive=2.2)


def kit():
    """{filename: samples} for the Punch House Kit and the Deep Dark Kit."""
    return {"stem_punch_kick.wav": kick(), "stem_punch_kick_low.wav": kick(f_end=43.65, decay=0.22),
            "stem_punch_clap.wav": clap(), "stem_punch_clap_wide.wav": clap(seed=5, tail=0.14, room=0.45),
            "stem_punch_hat.wav": hat(), "stem_punch_hat_open.wav": hat(True),
            "stem_punch_hat_soft.wav": hat(seed=6) * 0.6, "stem_punch_snare.wav": snare(),
            # (2026-11-07) the Deep Dark Kit: a heavier kick tuned to A1 (the tonic of the
            # dark drop's A minor), a softer click; a darker, roomier clap; a lower snare
            "stem_dark_kick.wav": kick(f_end=55.0, decay=0.22, hold=0.04, knock=0.12, click=0.15, drive=1.8),
            "stem_dark_clap.wav": clap(seed=7, tail=0.16, room=0.50, center=900.0),
            "stem_dark_snare.wav": snare(seed=8, f0=165.0),
            "stem_dark_hat.wav": hat(seed=9) * 0.7,
            # (2026-11-10) the warm palette's kick: barely pitched. The dark kick's
            # A1 body rings ~470 ms (within 20 dB of its peak, nearly the whole beat
            # at 122 bpm) and read as a held A under the F, D and E bars; this one
            # sweeps in 12 ms, holds 45 ms and decays 55 ms: ~205 ms of ring and
            # -16 dB at 150 ms (dark -2.9), a thump with no note
            "stem_deep_kick.wav": kick(**DEEP_KICK)}


def measure(x, sr=SR):
    """{crest_db, attack_ms, low_share_db, click_db, peak_db, rms_db} of a
    one-shot: crest over its first 250 ms; click_db is the share of the first
    15 ms's energy above 2 kHz (the transient a phone speaker plays)."""
    x = np.asarray(x, dtype=float)
    if x.ndim > 1:
        x = x.mean(axis=1)
    seg = x[: int(0.25 * sr)]
    head = x[: int(0.015 * sr)]
    H = np.abs(np.fft.rfft(head, 4096)) ** 2
    fh = np.fft.rfftfreq(4096, 1 / sr)
    click = H[fh > 2000].sum() / (H.sum() + 1e-20)
    pk = np.max(np.abs(seg)) + 1e-12
    rms = np.sqrt(np.mean(seg ** 2)) + 1e-12
    env = np.abs(x)
    i90 = int(np.argmax(env >= 0.9 * np.max(env)))
    X = np.abs(np.fft.rfft(x)) ** 2
    f = np.fft.rfftfreq(len(x), 1 / sr)
    low = X[f < 120].sum() / (X.sum() + 1e-20)
    return {"crest_db": round(20 * math.log10(pk / rms), 1), "attack_ms": round(1000 * i90 / sr, 2),
            "low_share_db": round(10 * math.log10(low + 1e-12), 1),
            "click_db": round(10 * math.log10(click + 1e-12), 1),
            "peak_db": round(20 * math.log10(pk), 1), "rms_db": round(20 * math.log10(rms), 1)}


def tonal_ring(x, sr=SR):
    """How much a kick sustains a note: {f0_hz, ring_ms, at_150ms_db}. f0 is
    the strongest 30-120 Hz partial 40-300 ms in; ring_ms how long the
    f0 band (+-1/3 octave) stays within 20 dB of its peak; at_150ms_db its
    level 150 ms in against that peak. A long ring at a fixed pitch is a
    held bass note under every chord (the dark kick: A1, 470 ms, -2.9 dB)."""
    from scipy.signal import butter, sosfiltfilt
    x = np.asarray(x, dtype=float)
    if x.ndim > 1:
        x = x.mean(axis=1)
    a, b = int(0.04 * sr), int(0.30 * sr)
    seg = x[a:b]
    X = np.abs(np.fft.rfft(seg * np.hanning(len(seg)), 1 << 16))
    f = np.fft.rfftfreq(1 << 16, 1 / sr)
    m = (f > 30) & (f < 120)
    f0 = float(f[m][np.argmax(X[m])])
    sos = butter(2, [f0 / 1.25, f0 * 1.25], btype="band", fs=sr, output="sos")
    y = sosfiltfilt(sos, x)
    h = int(0.005 * sr)
    n = len(y) // h
    e = 20 * np.log10(np.sqrt((y[:n * h].reshape(n, h) ** 2).mean(1)) + 1e-9)
    pk = float(e.max())
    ring = int(np.where(e > pk - 20)[0][-1]) * 5
    i150 = min(int(0.15 / 0.005), n - 1)
    return {"f0_hz": round(f0, 1), "ring_ms": ring, "at_150ms_db": round(float(e[i150]) - pk, 1)}
