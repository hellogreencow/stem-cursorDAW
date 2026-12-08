"""Measurements on rendered audio (numpy + scipy only).

Everything here works on a float array shaped (samples, channels) at a sample
rate, the way Ardour's real-level export writes it. Loudness follows ITU-R
BS.1770-4 / EBU R128 (K-weighting, 400 ms gated blocks for integrated, 3 s
windows for short-term, EBU Tech 3342 for loudness range); true peak is the
4x-oversampled peak (BS.1770 annex 2). Checked against pyloudnorm and
ffmpeg's ebur128 in tests/test_ears_analysis.py.
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np
from scipy import signal

EPS = 1e-12

# spectral balance bands (Hz)
BANDS = {
    "sub": (20, 60), "bass": (60, 250), "low_mid": (250, 500),
    "mid": (500, 2000), "presence": (2000, 5000), "brilliance": (5000, 10000),
    "air": (10000, 20000),
}


def db(x):
    return 10.0 * np.log10(np.maximum(x, EPS))


def load(path: str):
    """(audio (n, ch) float64, sample_rate). 32-bit float WAV included."""
    try:
        import soundfile as sf
        x, sr = sf.read(str(path), always_2d=True, dtype="float64")
        return x, int(sr)
    except ImportError:
        from scipy.io import wavfile
        sr, x = wavfile.read(str(path))
        if x.dtype.kind == "i":
            x = x.astype(np.float64) / float(np.iinfo(x.dtype).max)
        x = x.astype(np.float64)
        if x.ndim == 1:
            x = x[:, None]
        return x, int(sr)


def as2d(x):
    x = np.asarray(x, dtype=np.float64)
    return x[:, None] if x.ndim == 1 else x


# ------------------------------------------------------------ loudness

def _k_filters(sr):
    # BS.1770 pre-filter (high shelf +4 dB @ ~1.5 kHz) and RLB high-pass, for
    # any sample rate (the bilinear-transform form pyloudnorm uses)
    G, fc, Q = 3.99984385397, 1681.97445095, 0.7071752369554193
    K = math.tan(math.pi * fc / sr)
    Vh = 10 ** (G / 20)
    Vb = Vh ** 0.4996667741545416
    a0 = 1 + K / Q + K * K
    b1 = [(Vh + Vb * K / Q + K * K) / a0, 2 * (K * K - Vh) / a0, (Vh - Vb * K / Q + K * K) / a0]
    a1 = [1, 2 * (K * K - 1) / a0, (1 - K / Q + K * K) / a0]
    fc2, Q2 = 38.13547087613982, 0.5003270373253953
    K = math.tan(math.pi * fc2 / sr)
    a0 = 1 + K / Q2 + K * K
    b2 = [1, -2, 1]
    a2 = [1, 2 * (K * K - 1) / a0, (1 - K / Q2 + K * K) / a0]
    return (b1, a1), (b2, a2)


def k_weight(x, sr):
    x = as2d(x)
    (b1, a1), (b2, a2) = _k_filters(sr)
    y = signal.lfilter(b1, a1, x, axis=0)
    return signal.lfilter(b2, a2, y, axis=0)


def _block_power(y, sr, win, hop):
    n = y.shape[0]
    w, h = int(round(win * sr)), int(round(hop * sr))
    if n < w:
        return np.array([])
    starts = np.arange(0, n - w + 1, h)
    cs = np.vstack([np.zeros((1, y.shape[1])), np.cumsum(y * y, axis=0)])
    p = (cs[starts + w] - cs[starts]) / w     # mean square per channel
    return p.sum(axis=1)                      # channel weights 1.0 (L, R)


def _lufs(p):
    return -0.691 + 10 * np.log10(np.maximum(p, EPS))


def integrated_lufs(x, sr) -> float:
    y = k_weight(x, sr)
    p = _block_power(y, sr, 0.4, 0.1)
    if p.size == 0:
        return float("-inf")
    l = _lufs(p)
    p = p[l > -70]
    if p.size == 0:
        return float("-inf")
    rel = _lufs(p.mean()) - 10
    p2 = p[_lufs(p) > rel]
    return float(_lufs(p2.mean())) if p2.size else float("-inf")


def short_term(x, sr, hop=0.5):
    """(times of window centres in s, short-term LUFS per 3 s window)."""
    y = k_weight(x, sr)
    p = _block_power(y, sr, 3.0, hop)
    t = 1.5 + hop * np.arange(p.size)
    return t, _lufs(p)


def loudness_range(x, sr) -> float:
    _, st = short_term(x, sr, hop=0.1)
    st = st[st > -70]
    if st.size < 2:
        return 0.0
    rel = _lufs(np.mean(10 ** ((st + 0.691) / 10))) - 20
    st = st[st > rel]
    if st.size < 2:
        return 0.0
    return float(np.percentile(st, 95) - np.percentile(st, 10))


def true_peak_db(x, sr) -> float:
    x = as2d(x)
    over = 4 if sr < 96000 else 2
    y = signal.resample_poly(x, over, 1, axis=0)
    return float(20 * np.log10(max(np.max(np.abs(y)), EPS)))


def sample_peak_db(x) -> float:
    return float(20 * np.log10(max(np.max(np.abs(as2d(x))), EPS)))


def rms_db(x) -> float:
    x = as2d(x)
    return float(10 * np.log10(max(np.mean(x * x) * x.shape[1] / max(x.shape[1], 1), EPS)))


# ------------------------------------------------------------ spectrum

def stft_power(x, sr, n_fft=4096, hop=1024):
    """(freqs, frame times, power (freq, frame)) of the mono sum."""
    m = as2d(x).mean(axis=1)
    if m.size < n_fft:
        m = np.pad(m, (0, n_fft - m.size))
    f, t, Z = signal.stft(m, sr, nperseg=n_fft, noverlap=n_fft - hop, boundary=None,
                          padded=False)
    return f, t, (np.abs(Z) ** 2)


def band_levels(x, sr, bands=BANDS) -> dict:
    """Each band's share of the total power, in dB (0 = all of it)."""
    m = as2d(x).mean(axis=1)
    f, P = signal.welch(m, sr, nperseg=min(8192, max(256, m.size)))
    tot = P[(f >= 20) & (f <= 20000)].sum() + EPS
    return {k: round(float(db(P[(f >= lo) & (f < hi)].sum() / tot)), 2)
            for k, (lo, hi) in bands.items()}


def band_power_over_time(P, f, lo, hi):
    sel = (f >= lo) & (f < hi)
    return P[sel].sum(axis=0)


def third_octave_bands(lo=100.0, hi=10000.0):
    out, c = [], 1000.0 * 2 ** (round(3 * math.log2(lo / 1000.0)) / 3)
    while c <= hi * 1.001:
        out.append((c / 2 ** (1 / 6), c, c * 2 ** (1 / 6)))
        c *= 2 ** (1 / 3)
    return out


# ------------------------------------------------------------ stereo

def low_mono(x, sr, fc=150.0) -> dict:
    """How mono the lows are: side energy relative to mid below fc (dB) and
    the L/R correlation there. A mono sub reads -30 dB or lower."""
    x = as2d(x)
    if x.shape[1] < 2:
        return {"side_to_mid_db": -120.0, "correlation": 1.0, "side_power_db": -120.0}
    sos = signal.butter(4, fc, "low", fs=sr, output="sos")
    lo = signal.sosfilt(sos, x, axis=0)
    mid, side = (lo[:, 0] + lo[:, 1]) / 2, (lo[:, 0] - lo[:, 1]) / 2
    em, es = np.mean(mid ** 2), np.mean(side ** 2)
    c = np.corrcoef(lo[:, 0], lo[:, 1])[0, 1] if np.std(lo[:, 0]) > 0 and np.std(lo[:, 1]) > 0 else 1.0
    return {"side_to_mid_db": round(float(db(es / (em + EPS))), 1),
            "correlation": round(float(c), 3),
            "side_power_db": round(float(db(es)), 1)}


# ------------------------------------------------------------ dynamics

def crest_db(x) -> float:
    return round(sample_peak_db(x) - rms_db(x), 2)


# ------------------------------------------------------------ the mix report

def mix_report(x, sr, t0: float = 0.0) -> dict:
    """Everything about one stereo render. t0 = where the render starts in
    the song (s), so the loudness curve is in song time."""
    t, st = short_term(x, sr, hop=1.0)
    f, ft, P = stft_power(x, sr)
    tot = P[(f >= 20)].sum(axis=0) + EPS
    harsh = db(band_power_over_time(P, f, 2000, 5000) / tot)
    loud = tot > np.max(tot) * 1e-3
    return {
        "seconds": round(x.shape[0] / sr, 2),
        "integrated_lufs": round(integrated_lufs(x, sr), 2),
        "true_peak_dbtp": round(true_peak_db(x, sr), 2),
        "sample_peak_dbfs": round(sample_peak_db(x), 2),
        "loudness_range_lu": round(loudness_range(x, sr), 2),
        "crest_db": crest_db(x),
        "short_term": [[round(t0 + float(a), 1), round(float(b), 1)] for a, b in zip(t, st)],
        "max_short_term_lufs": round(float(np.max(st)), 2) if st.size else None,
        "bands_db": band_levels(x, sr),
        "harsh_2_5k_db": round(float(np.median(harsh[loud])), 2) if loud.any() else None,
        "harsh_2_5k_worst_db": round(float(np.percentile(harsh[loud], 95)), 2) if loud.any() else None,
        "low_end": low_mono(x, sr),
    }


# ------------------------------------------------------------ pairs

def masking(target, masker, sr, t0: float = 0.0, lo=150.0, hi=8000.0,
            margin_db: float = 0.0, hop=1024) -> Optional[dict]:
    """Where `masker` covers `target`: per 1/3-octave band, in the frames
    where the target is actually sounding in that band, how far the masker
    sits above (+) or below (-) it. Returns the worst contiguous band group
    that matters to the target (it carries real target energy) with the time
    span it happens in, or None when nothing gets within margin_db.
    """
    f, t, Pt = stft_power(target, sr, hop=hop)
    _, _, Pm = stft_power(masker, sr, hop=hop)
    n = min(Pt.shape[1], Pm.shape[1])
    Pt, Pm, t = Pt[:, :n], Pm[:, :n], t[:n]
    bands = third_octave_bands(lo, hi)
    tb = np.array([band_power_over_time(Pt, f, a, b) for a, _, b in bands])
    mb = np.array([band_power_over_time(Pm, f, a, b) for a, _, b in bands])
    t_tot = tb.sum(axis=0)
    if not np.any(t_tot > 0):
        return None
    active = t_tot > np.max(t_tot) * 10 ** (-30 / 10)        # target sounding
    share = tb[:, active].sum(axis=1) / (tb[:, active].sum() + EPS)
    important = share > 0.02                                  # carries >2% of the target
    marg = np.full(len(bands), -99.0)
    covered = np.zeros(len(bands))
    per_frame = db(mb + EPS) - db(tb + EPS)
    for i in range(len(bands)):
        if not important[i]:
            continue
        on = active & (tb[i] > np.max(tb[i]) * 10 ** (-25 / 10))
        if on.sum() < 3:
            continue
        marg[i] = float(np.median(per_frame[i, on]))
        covered[i] = float(np.mean(per_frame[i, on] > margin_db))
    hit = marg > margin_db
    if not hit.any():
        return {"masked": False, "worst_band_hz": None,
                "worst_margin_db": round(float(marg[important].max()), 1) if important.any() else None}
    # the strongest contiguous run of hit bands, weighted by target share
    best, run = None, []
    for i in range(len(bands) + 1):
        if i < len(bands) and hit[i]:
            run.append(i)
            continue
        if run:
            score = float(np.sum(share[run] * (marg[run] - margin_db)))
            if best is None or score > best[0]:
                best = (score, list(run))
            run = []
    idx = best[1]
    lo_hz, hi_hz = bands[idx[0]][0], bands[idx[-1]][2]
    centre = math.sqrt(lo_hz * hi_hz)
    over = np.mean(per_frame[idx], axis=0)
    on = active & (over > margin_db)
    times = t[on]
    span = _main_span(times, gap=4.0)
    return {
        "masked": True,
        "band_hz": [round(lo_hz), round(hi_hz)],
        "centre_hz": round(centre),
        "octaves": round(math.log2(hi_hz / lo_hz), 2),
        "margin_db": round(float(np.max(marg[idx])), 1),
        "median_margin_db": round(float(np.median(marg[idx])), 1),
        "target_share_db": round(float(db(share[idx].sum())), 1),
        "covered_fraction": round(float(np.mean(covered[idx])), 2),
        "span_s": [round(t0 + span[0], 1), round(t0 + span[1], 1)] if span else None,
    }


def _main_span(times, gap=4.0):
    if len(times) == 0:
        return None
    times = np.sort(times)
    spans, a, b = [], times[0], times[0]
    for x in times[1:]:
        if x - b > gap:
            spans.append((a, b)); a = x
        b = x
    spans.append((a, b))
    return max(spans, key=lambda s: s[1] - s[0])


def kick_bass(kick, bass, sr, hits_s, beat_s: float, lo=40.0, hi=120.0) -> dict:
    """Kick vs bass at every kick hit (hits_s: seconds from the render start).

    clash_db: bass energy minus kick energy in lo-hi Hz during the first
      80 ms of each hit (median); above about -6 dB the bass fights the kick.
    dip_db: how far the bass's 40-200 Hz level drops on the hit (first
      60 ms) against the middle of the beat (a quarter to a half beat
      after); a working sidechain dips 3 dB or more, none reads about 0.
    """
    kb = signal.butter(4, [lo, hi], "band", fs=sr, output="sos")
    bb = signal.butter(4, [40, 200], "band", fs=sr, output="sos")
    k = signal.sosfiltfilt(kb, as2d(kick).mean(axis=1))
    b1 = signal.sosfiltfilt(kb, as2d(bass).mean(axis=1))
    b2 = signal.sosfiltfilt(bb, as2d(bass).mean(axis=1))
    n = min(k.size, b1.size)

    def e(x, a, w):
        i, j = int(a * sr), int((a + w) * sr)
        if i < 0 or j > n or j <= i:
            return None
        return float(np.mean(x[i:j] ** 2))

    clash, dips = [], []
    for h in hits_s:
        ek, eb = e(k, h, 0.08), e(b1, h, 0.08)
        if ek and eb is not None and ek > EPS:
            clash.append(db(eb + EPS) - db(ek))
        on, mid = e(b2, h, 0.06), e(b2, h + 0.25 * beat_s, 0.25 * beat_s)
        if on is not None and mid is not None and mid > 1e-9:
            dips.append(db(mid) - db(on + EPS))
    return {
        "hits": len(hits_s),
        "clash_db": round(float(np.median(clash)), 1) if clash else None,
        "dip_db": round(float(np.median(dips)), 1) if dips else None,
    }


def onsets(x, sr, lo=40.0, hi=150.0, min_gap=0.2):
    """Low-band onset times (s): rising peaks of the band envelope. A fallback
    for kick hits when the kick's MIDI is not readable."""
    pad = int(0.05 * sr)                      # so a hit at 0 s still rises
    m = np.concatenate([np.zeros(pad), as2d(x).mean(axis=1)])
    sos = signal.butter(4, [lo, hi], "band", fs=sr, output="sos")
    y = signal.sosfilt(sos, m)
    env = np.sqrt(signal.sosfiltfilt(signal.butter(2, 30, fs=sr, output="sos"), y * y).clip(0))
    d = np.diff(env, prepend=env[0]).clip(0)
    peaks, _ = signal.find_peaks(d, height=np.max(d) * 0.2, distance=int(min_gap * sr))
    return [round(max(0, p - pad) / sr, 4) for p in peaks]
