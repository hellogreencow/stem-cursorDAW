"""Reference-aware ears: what a finished house drop measures like.

auto_mix used to balance tracks against each other with no idea what a
finished record sounds like. This module gives it a target: the average
tonal balance (1/3-octave spectrum relative to the total), loudness, crest
factor and stereo width per band of the loudest 30 s (the drop) of real,
released house records, and a distance from a mix to that target.

The shipped target (stem/data/tonal_targets/house_drop.json) was measured on
2026-11-04 from ten Creative Commons house / deep-house releases on the
Internet Archive (the Monofonicos netlabel, 2014-2021; each file's licence
and source URL is listed in the JSON). They are used to MEASURE spectra
only: nothing of them is in any output. Ten tracks from one netlabel is a
small, biased sample (underground deep/tech house mastering, not chart
pop): treat the curve as "a released house record", not "a hit".

    python -m stem.ears.reference build OUT.json a.mp3 b.mp3 ...   # build a target
    python -m stem.ears.reference compare mix.wav [--target house_drop]
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
from typing import Optional

import numpy as np

from stem.ears import analysis as A

TARGET_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "tonal_targets")
#: 1/3-octave band centres the curve is measured on (ISO 266, 31.5 Hz - 16 kHz)
CENTRES = [31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250,
           1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500, 16000]
#: bands the distance is taken over (31.5 Hz is too dependent on the kick's tuning)
DIST_LO, DIST_HI = 40, 16000
#: the reference mp3s carry nothing above ~16 kHz (encoder low-pass), so the
#: curve's total and its top band stop here: content a mix has above it is
#: neither counted as "too bright" nor allowed to dilute the rest (2026-11-05)
REF_CUTOFF_HZ = 16000.0
WIDTH_BANDS = {"low": (20, 150), "mid": (150, 2000), "high": (2000, 20000)}
#: mastering-style EQ moves a tonal fix may make: (kind, freq, (lo, hi) Hz region it answers)
TONAL_EQ = [("lowshelf", 60.0, (40, 63)), ("bell", 150.0, (80, 250)), ("bell", 500.0, (315, 800)),
            ("bell", 2000.0, (1000, 3150)), ("bell", 5000.0, (4000, 8000)), ("highshelf", 10000.0, (10000, 16000))]


def loudest_window(x, sr, seconds=30.0):
    """(start_s, end_s) of the loudest `seconds` by short-term loudness."""
    dur = x.shape[0] / sr
    if dur <= seconds:
        return 0.0, dur
    t, st = A.short_term(x, sr, hop=1.0)
    p = 10 ** (np.nan_to_num(st, nan=-120.0, neginf=-120.0) / 10)
    w = max(1, int(seconds - 3))
    if p.size <= w:
        return 0.0, seconds
    s = np.convolve(p, np.ones(w), "valid")
    i = int(np.argmax(s))
    a = max(0.0, t[i] - 1.5)
    return a, min(dur, a + seconds)


def band_power(x, sr, cutoff=REF_CUTOFF_HZ):
    """Absolute 1/3-octave band powers (linear, on CENTRES) of the mono sum,
    each band clipped at `cutoff`; plus the total power 20 Hz-cutoff."""
    from scipy import signal
    m = A.as2d(x).mean(axis=1)
    f, P = signal.welch(m, sr, nperseg=min(16384, max(256, m.size)))
    cut = cutoff or 20000.0
    tot = float(P[(f >= 20) & (f < cut)].sum())
    out = []
    for c in CENTRES:
        lo, hi = c / 2 ** (1 / 6), min(c * 2 ** (1 / 6), cut)
        out.append(float(P[(f >= lo) & (f < hi)].sum()) if hi > lo else 0.0)
    return out, tot


def curve(x, sr, cutoff=REF_CUTOFF_HZ):
    """1/3-octave band levels relative to the total power 20 Hz-cutoff, dB,
    on CENTRES (a band above the cutoff reads -120)."""
    pw, tot = band_power(x, sr, cutoff)
    return [float(A.db(v / (tot + A.EPS))) if v > 0 else -120.0 for v in pw]


def width(x, sr):
    """side-over-mid level per WIDTH_BANDS, dB (very negative = mono)."""
    from scipy import signal
    x = A.as2d(x)
    if x.shape[1] < 2:
        return {k: -60.0 for k in WIDTH_BANDS}
    mid, side = (x[:, 0] + x[:, 1]) / 2, (x[:, 0] - x[:, 1]) / 2
    f, Pm = signal.welch(mid, sr, nperseg=8192)
    _, Ps = signal.welch(side, sr, nperseg=8192)
    return {k: round(float(A.db(Ps[(f >= lo) & (f < hi)].sum() / (Pm[(f >= lo) & (f < hi)].sum() + A.EPS))), 1)
            for k, (lo, hi) in WIDTH_BANDS.items()}


def profile(x, sr, window: Optional[tuple] = None, seconds=30.0, cutoff=REF_CUTOFF_HZ) -> dict:
    """The drop's tonal balance, loudness, crest and width. window=(a, b) s
    measures that span; default the loudest `seconds`."""
    a, b = window if window else loudest_window(x, sr, seconds)
    seg = A.as2d(x)[int(a * sr):int(b * sr)]
    return {"window_s": [round(a, 1), round(b, 1)], "curve_db": [round(v, 2) for v in curve(seg, sr, cutoff)],
            "cutoff_hz": cutoff,
            "lufs": round(A.integrated_lufs(seg, sr), 2), "crest_db": round(A.crest_db(seg), 2),
            "true_peak_db": round(A.true_peak_db(seg, sr), 2), "width_db": width(seg, sr)}


def _sel(cutoff=REF_CUTOFF_HZ):
    """bands the distance counts: 40 Hz up to the last band that starts
    below the reference's cutoff"""
    cut = cutoff or 20000.0
    return [i for i, c in enumerate(CENTRES) if DIST_LO <= c <= DIST_HI and c / 2 ** (1 / 6) < cut]


def distance(prof: dict, target: dict) -> dict:
    """{"tonal_db": RMS dB gap to the target curve over 40 Hz-16 kHz,
    "outside_db": the same counting only what lies outside the reference
    tracks' own spread (1 std), "bands": per-band gap (mix - target)}."""
    idx = _sel(target.get("cutoff_hz", REF_CUTOFF_HZ))
    d = np.array([prof["curve_db"][i] - target["mean_db"][i] for i in idx])
    sd = np.array([max(0.5, target["std_db"][i]) for i in idx])
    out = np.sign(d) * np.maximum(np.abs(d) - sd, 0)
    return {"tonal_db": round(float(np.sqrt(np.mean(d ** 2))), 2),
            "outside_db": round(float(np.sqrt(np.mean(out ** 2))), 2),
            "lufs_gap": round(prof["lufs"] - target["lufs"], 2) if "lufs" in prof else None,
            "crest_gap": round(prof["crest_db"] - target["crest_db"], 2) if "crest_db" in prof else None,
            "cutoff_hz": target.get("cutoff_hz", REF_CUTOFF_HZ),
            "bands": {str(CENTRES[i]): round(float(v), 1) for i, v in zip(idx, d)}}


def region_gaps(prof: dict, target: dict) -> dict:
    """mean gap (mix - target, dB) in each named region (REGIONS)."""
    out = {}
    for name, (lo, hi) in REGIONS.items():
        g = [prof["curve_db"][i] - target["mean_db"][i] for i, c in enumerate(CENTRES) if lo <= c <= hi]
        out[name] = round(float(np.mean(g)), 2)
    return out


# ------------------------------------------------- fix the tone at the source
# (2026-11-05) A mastering EQ capped at -9 dB/band could not take +5-9 dB of
# fizz out of the hit, and it dulls everything at once. A producer cuts the
# parts that make the fizz. From each part's solo render (band powers) the
# excess in a region is shared out to the parts that carry most of it.
#: region -> (lo, hi) band centres
REGIONS = {"sub": (40, 50), "lowmid": (315, 800), "presence": (1000, 3150),
           "upper": (4000, 6300), "air": (8000, 16000)}
#: region -> the track EQ move that answers it
REGION_EQ = {"sub": {"kind": "low_shelf", "freq_hz": 45.0},
             "lowmid": {"kind": "bell", "freq_hz": 500.0, "bandwidth_oct": 1.3},
             "presence": {"kind": "bell", "freq_hz": 1800.0, "bandwidth_oct": 1.6},
             "upper": {"kind": "bell", "freq_hz": 5000.0, "bandwidth_oct": 1.0},
             "air": {"kind": "high_shelf", "freq_hz": 8000.0}}
#: deepest cut per role per region (dB); a role missing from a region is not cut there.
#: The kick's click and the bass's sub are the punch: the kick is only cut under 50 Hz.
SOURCE_CAPS = {
    "sub": {"kick": -6.0, "bass": -6.0},
    "lowmid": {"bass": -6.0, "keys": -6.0, "pad": -6.0, "lead": -3.0, "vocal": -3.0},
    "presence": {"lead": -6.0, "vocal": -6.0, "keys": -9.0, "pad": -9.0, "perc": -9.0, "tops": -9.0, "bass": -9.0},
    "upper": {"lead": -6.0, "vocal": -6.0, "keys": -9.0, "pad": -9.0, "perc": -9.0, "tops": -9.0},
    "air": {"lead": -9.0, "vocal": -9.0, "keys": -12.0, "pad": -12.0, "perc": -12.0, "tops": -12.0, "bass": -12.0},
}


def pool_powers(spans) -> dict:
    """Band powers of several stretches as one: spans = [({track: [power per
    band]}, seconds), ...]; each part's power is the duration-weighted mean, a
    part absent from a stretch counting as silent there."""
    total = sum(float(sec) for _, sec in spans)
    if total <= 0:
        return {}
    out = {}
    for powers, sec in spans:
        w = float(sec) / total
        for t, p in powers.items():
            acc = out.setdefault(t, [0.0] * len(p))
            for i, v in enumerate(p):
                acc[i] += w * float(v)
    return out


def region_carriers(powers: dict, prof: dict, target: dict, min_gap=1.5, min_share=0.2) -> dict:
    """{track: why} for the parts carrying at least `min_share` of a region
    that is more than `min_gap` dB over the target: bringing one up would
    put the excess back."""
    gaps = region_gaps(prof, target)
    out = {}
    for region, (lo, hi) in REGIONS.items():
        if gaps[region] < min_gap:
            continue
        idx = [i for i, c in enumerate(CENTRES) if lo <= c <= hi]
        pr = {t: float(sum(p[i] for i in idx)) for t, p in powers.items()}
        total = sum(pr.values())
        for t, v in pr.items():
            if total > 0 and v / total >= min_share and t not in out:
                out[t] = (f"carries {100 * v / total:.0f}% of {lo}-{hi} Hz, "
                          f"{gaps[region]:+.1f} dB over the reference")
    return out


def source_moves(powers: dict, prof: dict, target: dict, roles: Optional[dict] = None,
                 amount=0.8, min_gap=1.5, min_move=0.5) -> list:
    """Per-track EQ cuts that take a region's excess out where it comes from.

    powers: {track: [linear band power on CENTRES]} from each part's solo
    render of the same span (band_power); prof: the mix's profile; roles:
    {track: role}. A region more than `min_gap` dB over the target asks for
    `amount` of its gap: the parts carrying most of the region's power are cut
    first, each down to its role's cap, until the region's summed power has
    dropped by that much. Returns [{"track", "region", "kind", "freq_hz",
    "gain_db" (the cut, dB), "share" (the part's share of the region), "why"}];
    parts are never boosted (a region under the target is left alone)."""
    roles = roles or {}
    gaps = region_gaps(prof, target)
    moves = []
    for region, (lo, hi) in REGIONS.items():
        gap = gaps[region]
        if gap < min_gap:
            continue
        idx = [i for i, c in enumerate(CENTRES) if lo <= c <= hi]
        pr = {t: float(sum(p[i] for i in idx)) for t, p in powers.items()}
        total = sum(pr.values())
        if total <= 0:
            continue
        need = total * (1 - 10 ** (-amount * gap / 10))
        caps = SOURCE_CAPS[region]
        for t in sorted(pr, key=lambda k: -pr[k]):
            cap = caps.get(roles.get(t, ""))
            if need <= total * 1e-6:
                break
            if cap is None or pr[t] <= 0:
                continue
            most = pr[t] * (1 - 10 ** (cap / 10))
            g = cap if need >= most else 10 * math.log10(1 - need / pr[t])
            need -= pr[t] * (1 - 10 ** (g / 10))
            if g > -min_move:
                continue
            mv = dict(REGION_EQ[region])
            mv.update({"track": t, "region": region, "gain_db": round(g, 1), "cap_db": cap,
                       "share": round(pr[t] / total, 2),
                       "why": f"{lo}-{hi} Hz is {gap:+.1f} dB vs the reference; {t} carries "
                              f"{100 * pr[t] / total:.0f}% of it"})
            moves.append(mv)
    return moves


def tonal_eq(prof: dict, target: dict, amount=0.7, max_db=6.0, min_db=1.0, current=None) -> list:
    """Mastering EQ moves toward the target: [{"kind", "freq", "gain_db", "q"}]
    from the mean gap in each TONAL_EQ region (a fraction `amount` of it,
    clipped to +-max_db, moves under min_db dropped). gain_db is the band's
    new setting: `current` ({freq: gain already on the EQ}) is added, so a
    second pass refines the first instead of replacing it."""
    current = current or {}
    moves = []
    for kind, f, (lo, hi) in TONAL_EQ:
        gaps = [prof["curve_db"][i] - target["mean_db"][i] for i, c in enumerate(CENTRES) if lo <= c <= hi]
        if not gaps:
            continue
        g = float(np.clip(-amount * np.mean(gaps), -max_db, max_db))
        if abs(g) >= min_db:
            cur = float(current.get(f, 0.0))
            moves.append({"kind": kind, "freq": f, "gain_db": round(float(np.clip(cur + g, -1.5 * max_db, 1.5 * max_db)), 1),
                          "move_db": round(g, 1), "q": 0.8,
                          "why": f"{lo}-{hi} Hz is {np.mean(gaps):+.1f} dB vs the reference"})
    return moves


def load_target(name_or_path: str = "house_drop") -> dict:
    p = name_or_path if os.path.isfile(name_or_path) else os.path.join(TARGET_DIR, name_or_path + ".json")
    with open(p) as f:
        return json.load(f)


def decode(path: str):
    """(x, sr) of any audio file (ffmpeg decodes to 48 kHz stereo float)."""
    if path.lower().endswith(".wav"):
        try:
            return A.load(path)
        except Exception:
            pass
    with tempfile.TemporaryDirectory() as d:
        w = os.path.join(d, "x.wav")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", path, "-ac", "2", "-ar", "48000",
                        "-c:a", "pcm_f32le", w], check=True, timeout=600)
        return A.load(w)


def build_target(profiles: list, sources: Optional[list] = None, name="house_drop") -> dict:
    C = np.array([p["curve_db"] for p in profiles])
    W = {k: round(float(np.mean([p["width_db"][k] for p in profiles])), 1) for k in WIDTH_BANDS}
    return {"name": name, "centres_hz": CENTRES, "n": len(profiles),
            "mean_db": [round(float(v), 2) for v in C.mean(axis=0)],
            "std_db": [round(float(v), 2) for v in C.std(axis=0)],
            "lufs": round(float(np.mean([p["lufs"] for p in profiles])), 2),
            "lufs_range": [round(float(min(p["lufs"] for p in profiles)), 1), round(float(max(p["lufs"] for p in profiles)), 1)],
            "crest_db": round(float(np.mean([p["crest_db"] for p in profiles])), 2),
            "width_db": W, "sources": sources or []}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["build"] and len(argv) >= 3:
        profs = [profile(*decode(p)) for p in argv[2:]]
        t = build_target(profs, [{"file": os.path.basename(p)} for p in argv[2:]])
        with open(argv[1], "w") as f:
            json.dump(t, f, indent=1)
        print(json.dumps({k: t[k] for k in ("n", "lufs", "crest_db", "width_db")}))
        return 0
    if argv[:1] == ["compare"] and len(argv) >= 2:
        tname = argv[argv.index("--target") + 1] if "--target" in argv else "house_drop"
        p = profile(*decode(argv[1]))
        print(json.dumps({"profile": {k: p[k] for k in ("window_s", "lufs", "crest_db", "width_db")},
                          "distance": distance(p, load_target(tname))}, indent=1))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
