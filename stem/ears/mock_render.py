"""A small synth that renders a MockBridge session, so listen / auto_mix
run closed-loop in tests without Ardour.

It honours what the ears and their fixes touch: each track's fader and
gain curve, mute, ACE EQ bells and shelves (RBJ biquads), the Stereo
Balance Control's level curve (the sidechain pump) and its mono switch,
the master limiter's ceiling (a clip at that level). Instruments are
guessed from the track name: kicks are pitch-dropping sines, other drums
noise bursts, a bass a stereo-detuned sine, pads wide detuned saws,
vocals a formant-shaped tone, everything else a plucked saw.
"""
from __future__ import annotations

import math

import numpy as np
from scipy import signal

from .critic import role_of

SR = 22050


def _db2(x):
    return 10 ** (x / 20.0)


def _curve(points, times_beats, default=0.0):
    if not points:
        return np.full_like(times_beats, default, dtype=float)
    b = np.array([p[0] for p in points], float)
    v = np.array([p[1] for p in points], float)
    return np.interp(times_beats, b, v)


def _peq(x, sr, f0, gain_db, bw_oct=1.0, kind="bell"):
    A = 10 ** (gain_db / 40)
    w0 = 2 * math.pi * min(f0, sr * 0.45) / sr
    if kind == "bell":
        alpha = math.sin(w0) * math.sinh(math.log(2) / 2 * bw_oct * w0 / math.sin(w0))
        b = [1 + alpha * A, -2 * math.cos(w0), 1 - alpha * A]
        a = [1 + alpha / A, -2 * math.cos(w0), 1 - alpha / A]
    else:
        S = 1.0
        alpha = math.sin(w0) / 2 * math.sqrt((A + 1 / A) * (1 / S - 1) + 2)
        c, sa = math.cos(w0), 2 * math.sqrt(A) * alpha
        if kind == "low_shelf":
            b = [A * ((A + 1) - (A - 1) * c + sa), 2 * A * ((A - 1) - (A + 1) * c), A * ((A + 1) - (A - 1) * c - sa)]
            a = [(A + 1) + (A - 1) * c + sa, -2 * ((A - 1) + (A + 1) * c), (A + 1) + (A - 1) * c - sa]
        else:
            b = [A * ((A + 1) + (A - 1) * c + sa), -2 * A * ((A - 1) + (A + 1) * c), A * ((A + 1) + (A - 1) * c - sa)]
            a = [(A + 1) - (A - 1) * c + sa, 2 * ((A - 1) - (A + 1) * c), (A + 1) - (A - 1) * c - sa]
    return signal.lfilter(np.array(b) / a[0], np.array(a) / a[0], x, axis=0)


def _voice(role, pitch, dur, sr, rng):
    n = max(1, int(dur * sr))
    t = np.arange(n) / sr
    f = 440.0 * 2 ** ((pitch - 69) / 12)
    if role == "kick":
        n = int(0.3 * sr); t = np.arange(n) / sr
        ph = 2 * math.pi * np.cumsum(55 + 90 * np.exp(-t * 40)) / sr
        y = np.sin(ph) * np.exp(-t * 9)
        return np.stack([y, y], 1)
    if role in ("perc", "tops"):
        n = int(0.12 * sr); t = np.arange(n) / sr
        y = rng.standard_normal(n) * np.exp(-t * 35)
        lo = 300 if role == "perc" else 5000
        y = signal.sosfilt(signal.butter(2, [lo, min(lo * 4, sr * 0.45)], "band", fs=sr, output="sos"), y)
        return np.stack([y, y], 1)
    env = np.minimum(1, t / 0.01) * np.minimum(1, (dur - t).clip(0) / 0.02 + 0.0)
    if role == "bass":
        l = np.sin(2 * math.pi * f * t) + 0.3 * np.sin(4 * math.pi * f * t)
        r = np.sin(2 * math.pi * f * 1.006 * t + 0.9) + 0.3 * np.sin(4 * math.pi * f * 1.006 * t)
        return np.stack([l * env, r * env], 1) * 0.8
    if role == "pad":
        def saw(ff):
            return sum(np.sin(2 * math.pi * ff * k * t) / k for k in range(1, 9))
        return np.stack([saw(f * 0.995) * env, saw(f * 1.005) * env], 1) * 0.35
    if role == "vocal":
        y = sum(np.sin(2 * math.pi * f * k * t) * (1.0 / k) * (1.6 if 400 < f * k < 900 else 1.0)
                for k in range(1, 12))
        y = y * env * 0.5
        return np.stack([y, y], 1)
    y = sum(np.sin(2 * math.pi * f * k * t) / k for k in range(1, 7)) * np.exp(-t * 4) * env * 0.6
    return np.stack([y, y], 1)


def render(bridge, start_beat, end_beat, solo=None, sr=SR) -> np.ndarray:
    spb = 60.0 / float(bridge.tempo)
    n = int((end_beat - start_beat) * spb * sr)
    out = np.zeros((n, 2))
    rng = np.random.default_rng(7)
    for tid, tr in bridge.tracks.items():
        if solo and tid not in solo:
            continue
        if tr.muted and not solo:
            continue
        role = role_of(tr.name)
        y = np.zeros((n, 2))
        for note in bridge.notes.get(tid, []):
            if note.start_beat + note.length_beats <= start_beat or note.start_beat >= end_beat:
                continue
            v = _voice(role, note.pitch, note.length_beats * spb, sr, rng) * (note.velocity / 127.0)
            i = int((note.start_beat - start_beat) * spb * sr)
            j0 = max(0, -i)
            i = max(0, i)
            m = min(n - i, v.shape[0] - j0)
            if m > 0:
                y[i:i + m] += v[j0:j0 + m]
        times = start_beat + np.arange(n) / sr / spb
        lanes = bridge.automation.get(tid, {})
        g = lanes.get("gain")
        gain = (_curve(g["points"], times) if g and g["mode"] == "play" and g["points"]
                else np.full(n, float(tr.gain_db)))
        for i, p in enumerate(tr.plugins):
            params = {k: v["value"] for k, v in (p.get("params") or {}).items()}
            if p.get("name") == "ACE EQ" and params.get("Enable", 1) >= 0.5:
                for s in "1234":
                    if params.get(f"Filter {s}", 0) >= 0.5 and params.get(f"Gain {s}", 0):
                        y = _peq(y, sr, params[f"Frequency {s}"], params[f"Gain {s}"],
                                 params.get(f"Bandwidth {s}", 1.0))
                for s, kind in (("L", "low_shelf"), ("H", "high_shelf")):
                    if params.get(f"Filter {s}", 0) >= 0.5 and params.get(f"Gain {s}", 0):
                        y = _peq(y, sr, params[f"Frequency {s}"], params[f"Gain {s}"], kind=kind)
            if p.get("name") == "Stereo Balance Control":
                lane = lanes.get(f"plugin:{i}:Trim/Gain [dB]")
                if lane and lane["mode"] == "play" and lane["points"]:
                    gain = gain + _curve(lane["points"], times)
                if params.get("Channel Assignment", 0) == 4:
                    mono = y.mean(axis=1, keepdims=True)
                    y = np.repeat(mono, 2, axis=1)
        out += y * _db2(gain)[:, None]
    ceiling = None
    for p in bridge.buses["Master"].plugins:
        if "Limiter" in (p.get("name") or ""):
            ceiling = p["params"]["Threshold"]["value"]
    if ceiling is not None:
        c = _db2(ceiling)
        out = np.clip(out, -c, c)
    return out
