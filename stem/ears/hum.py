"""Hum to MIDI: a voice memo becomes notes Stem can write into Ardour.

Melody: pYIN pitch tracking (librosa) on the memo, cut into notes where the
voice starts, stops, jumps pitch or re-attacks, each note's pitch the
median of its steady middle (the scoop into a note and the vibrato are
ignored), timed to the detected tempo, quantized to a grid and snapped to
the detected key's scale.

Beatbox: onsets on the percussive part, each hit sorted into kick / snare /
hat by its spectrum in the first 50 ms (low-band share, spectral centroid,
high-band share, flatness) and written as GM drum notes (36 / 38 / 42).

An iPhone voice memo is .m4a (AAC) or .caf; anything ffmpeg reads works:
it is converted to mono 22.05 kHz first. librosa is an optional dependency
(requirements-audio.txt); everything else is numpy/scipy.
"""
from __future__ import annotations

import math
import shutil
import subprocess
from typing import Optional

import numpy as np
from scipy import signal

SR = 22050
HOP = 256
KICK, SNARE, HAT = 36, 38, 42
PART_PITCH = {"kick": KICK, "snare": SNARE, "hat": HAT}
SCALES = {"major": (0, 2, 4, 5, 7, 9, 11), "minor": (0, 2, 3, 5, 7, 8, 10)}
NAMES_SHARP = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def _librosa():
    try:
        import librosa
        return librosa
    except ImportError as e:
        raise RuntimeError("hum transcription needs librosa: pip install -r requirements-audio.txt") from e


def decode(path: str, sr: int = SR) -> np.ndarray:
    """Any audio file ffmpeg can read (m4a, caf, wav, mp3, ...) as mono float,
    at its recorded level."""
    ff = shutil.which("ffmpeg")
    if not ff:
        raise RuntimeError("ffmpeg is needed to read voice memos")
    r = subprocess.run([ff, "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(sr),
                        "-f", "f32le", "-"], capture_output=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg could not read {path}: {r.stderr.decode()[-300:]}")
    y = np.frombuffer(r.stdout, dtype=np.float32).astype(np.float64)
    if y.size == 0:
        raise RuntimeError(f"{path} decoded to no audio")
    return y


# A new memo is not a studio take (2026-11-09). Every threshold in this file
# is relative to the memo's loudest moment (syllables 20 dB under it are
# breath, notes 35 dB under it are room), so ONE loud non-voice event breaks
# them: an 8 ms tap on the phone (starting/stopping the recording, a knock)
# on a synthetic sung beatbox took syllable_onsets from 17 syllables to 1.
# condition() fixes what it can before anything listens, and says what it did;
# a clean memo (Oli's of Nov 4) passes through untouched.
FRAME_S = 0.02
BUMP_DB = 12.0          # a bump stands this far over the voice's level ...
BUMP_MAX_S = 0.05       # ... for no longer than this (a sung syllable lasts longer)
RUMBLE_SHARE = 0.5      # energy share under 60 Hz that means handling / wind
NOISY_DB = 20.0         # voice over background (voice_level's estimate) under this: noisy
DC_SHARE = 0.01         # |mean| over this share of the peak is an offset


def _frames_db(y, sr, frame_s=FRAME_S):
    n = max(1, int(frame_s * sr))
    k = y.size // n
    if k == 0:
        return np.array([20 * np.log10(max(np.sqrt(np.mean(y ** 2)), 1e-9))]), n
    f = y[: k * n].reshape(k, n)
    return 20 * np.log10(np.maximum(np.sqrt(np.mean(f ** 2, axis=1)), 1e-9)), n


def voice_level(y, sr=SR) -> dict:
    """Frame levels (20 ms RMS, dBFS): the floor (10th percentile), the
    voice (90th percentile of frames 6 dB over the floor), the gap between
    them (an SNR estimate) and the seconds of sound within 20 dB of the
    voice (and over the floor)."""
    db, n = _frames_db(y, sr)
    floor = float(np.percentile(db, 10))
    act = db[db > floor + 6]
    voice = float(np.percentile(act, 90)) if act.size else float(np.max(db))
    active = int(np.sum(db > max(floor + 6, voice - 20)))
    return {"floor_db": round(floor, 1), "voice_db": round(voice, 1), "snr_db": round(voice - floor, 1),
            "active_s": round(active * n / sr, 2), "frames_db": db, "frame_n": n}


def find_bumps(y, sr=SR, bump_db=BUMP_DB, max_s=BUMP_MAX_S) -> list:
    """[(start, end) samples] of short events far louder than the voice:
    taps, knocks, mic hits. A run of frames over voice + bump_db that is no
    longer than max_s."""
    lv = voice_level(y, sr)
    db, n = lv["frames_db"], lv["frame_n"]
    over = db > lv["voice_db"] + bump_db
    out, i = [], 0
    while i < over.size:
        if not over[i]:
            i += 1
            continue
        j = i
        while j + 1 < over.size and over[j + 1]:
            j += 1
        if (j - i + 1) * n <= max_s * sr + 1e-9:
            out.append((max(0, i * n - n // 4), min(y.size, (j + 1) * n + n // 4)))
        i = j + 1
    return out


def condition(y, sr=SR) -> tuple:
    """(y, report): a decoded memo made safe for the ears, normalised to a
    0.9 peak. Fixes only what it finds (each fix named in report["applied"]):
    a DC offset, handling rumble under 60 Hz, short bumps (brought down to the
    voice's level). Warns (report["warnings"]) about what it cannot fix: a
    very short, very quiet or noisy memo."""
    y = np.asarray(y, dtype=np.float64).copy()
    peak = float(np.max(np.abs(y))) if y.size else 0.0
    rep = {"seconds": round(y.size / sr, 2), "peak_dbfs": round(float(20 * np.log10(max(peak, 1e-9))), 1),
           "applied": [], "warnings": []}
    if peak <= 0:
        rep["warnings"].append("silent: the memo has no sound in it")
        rep.update({"floor_db": None, "voice_db": None, "snr_db": None, "active_s": 0.0})
        return y, rep
    m = float(np.mean(y))
    if abs(m) > DC_SHARE * peak:
        y -= m
        rep["applied"].append(f"dc offset removed ({m:+.4f})")
    if y.size > 4096:
        S = np.abs(np.fft.rfft(y)) ** 2
        f = np.fft.rfftfreq(y.size, 1 / sr)
        share = float(S[f < 60].sum() / max(S.sum(), 1e-20))
        if share > RUMBLE_SHARE:
            from scipy import signal
            y = signal.sosfiltfilt(signal.butter(2, 70, "high", fs=sr, output="sos"), y)
            rep["applied"].append(f"rumble under 60 Hz cut ({share:.0%} of the energy)")
    bumps = find_bumps(y, sr)
    if bumps:
        lv = voice_level(y, sr)
        target = 10 ** ((lv["voice_db"]) / 20) * 1.41        # a sine-like peak at the voice's RMS
        for a, b in bumps:
            seg = y[a:b]
            pk = float(np.max(np.abs(seg)))
            if pk > target:
                y[a:b] = seg * (target / pk)
        rep["applied"].append(f"{len(bumps)} bump(s) brought down to the voice's level at "
                              + ", ".join(f"{(a + b) / 2 / sr:.2f} s" for a, b in bumps))
    peak2 = float(np.max(np.abs(y)))
    if peak2 > 0:
        y = y / peak2 * 0.9
    lv = voice_level(y, sr)
    rep.update({k: lv[k] for k in ("floor_db", "voice_db", "snr_db", "active_s")})
    if lv["active_s"] < 1.0:
        rep["warnings"].append(f"short: {lv['active_s']} s of sound (a few syllables at most)")
    if rep["peak_dbfs"] < -40:
        rep["warnings"].append(f"quiet: the recording peaks at {rep['peak_dbfs']} dBFS (normalised up)")
    if lv["snr_db"] < NOISY_DB:
        rep["warnings"].append(f"noisy: the voice is only {lv['snr_db']} dB over the background")
    return y, rep


def load_memo(path: str, sr: int = SR) -> tuple:
    """(audio, report): decode + condition."""
    return condition(decode(path, sr), sr)


def load_audio(path: str, sr: int = SR) -> np.ndarray:
    """Any audio file ffmpeg can read (m4a, caf, wav, mp3, ...) as mono float,
    conditioned (condition()) and normalised to a 0.9 peak."""
    return load_memo(path, sr)[0]


# ------------------------------------------------------------ tempo

def fold_bpm(bpm: float, lo: float = 80.0, hi: float = 160.0) -> float:
    while bpm < lo:
        bpm *= 2
    while bpm >= hi:
        bpm /= 2
    return bpm


def tempo_from_onsets(onsets_s, lo=80.0, hi=160.0) -> Optional[float]:
    """Tempo whose 16th-note grid best fits the onsets (comb search)."""
    t = np.asarray(sorted(onsets_s))
    if t.size < 4:
        return None
    best, score_best = None, -1
    for bpm in np.arange(lo, hi, 0.25):
        step = 60.0 / bpm / 4
        ph = (t - t[0]) / step
        err = np.abs(ph - np.round(ph)) * step          # seconds off the grid
        # reward fits to 8ths and beats more than to 16ths
        ph8 = (t - t[0]) / (step * 2)
        on8 = np.abs(ph8 - np.round(ph8)) * step * 2 < 0.03
        s = np.mean(np.exp(-(err / 0.02) ** 2)) + 0.3 * np.mean(on8)
        if s > score_best + 1e-9:
            best, score_best = bpm, s
    return float(best)


def detect_tempo(y, sr, onsets_s=None) -> dict:
    lb = _librosa()
    env = lb.onset.onset_strength(y=y, sr=sr, hop_length=HOP)
    lt = float(np.atleast_1d(lb.feature.tempo(onset_envelope=env, sr=sr, hop_length=HOP))[0])
    comb = tempo_from_onsets(onsets_s) if onsets_s is not None else None
    bpm = comb if comb else fold_bpm(lt)
    return {"bpm": round(bpm, 2), "librosa_bpm": round(lt, 2),
            "grid_fit_bpm": round(comb, 2) if comb else None}


# ------------------------------------------------------------ melody

_PYIN = {}


def _pyin(y, sr, fmin=65.0, fmax=1100.0):
    key = (id(y), y.size, sr, fmin, fmax)
    if key not in _PYIN:
        _PYIN.clear()
        _PYIN[key] = _librosa().pyin(y, fmin=fmin, fmax=fmax, sr=sr, frame_length=2048, hop_length=HOP)
    return _PYIN[key]


def transcribe_melody(y, sr=SR, fmin=65.0, fmax=1100.0, min_note_s=0.07) -> list:
    """Notes in seconds: [{start, end, midi (float), pitch (int), velocity}]."""
    lb = _librosa()
    f0, voiced, prob = _pyin(y, sr, fmin, fmax)
    midi = lb.hz_to_midi(np.where(np.isfinite(f0), f0, np.nan))
    rms = lb.feature.rms(y=y, frame_length=1024, hop_length=HOP)[0]
    n = min(len(midi), len(rms))
    midi, voiced, rms = midi[:n], voiced[:n], rms[:n]
    rdb = 20 * np.log10(np.maximum(rms, 1e-6))
    loud = rdb > (np.max(rdb) - 35)
    v = voiced & loud & np.isfinite(midi)
    t = lb.frames_to_time(np.arange(n), sr=sr, hop_length=HOP)
    onset_f = set(lb.onset.onset_detect(y=y, sr=sr, hop_length=HOP, backtrack=True, units="frames").tolist())
    # smooth pitch for change detection (kills vibrato)
    sm = signal.medfilt(np.nan_to_num(midi, nan=0.0), 9)
    w = max(3, int(0.06 * sr / HOP))
    notes = []

    def emit(a, b):
        if b - a < max(2, int(min_note_s * sr / HOP)):
            return
        seg = midi[a:b]
        k0, k1 = a + int((b - a) * 0.25), a + max(int((b - a) * 0.85), int((b - a) * 0.25) + 1)
        core = midi[k0:k1]
        core = core[np.isfinite(core)]
        if core.size == 0:
            core = seg[np.isfinite(seg)]
        m = float(np.median(core))
        vel = int(np.clip(60 + 2.0 * (np.max(rdb[a:b]) - np.max(rdb) + 20), 40, 120))
        notes.append({"start": float(t[a]), "end": float(t[min(b, n - 1)]), "midi": round(m, 2),
                      "pitch": int(round(m)), "velocity": vel})

    i = 0
    while i < n:
        if not v[i]:
            i += 1
            continue
        j = i
        while j < n and v[j]:
            j += 1
        # split the voiced run at pitch steps and at re-attacks
        a = i
        k = i + w
        while k < j - w:
            before = np.median(sm[k - w:k])
            after = np.median(sm[k:k + w])
            step = abs(after - before) > 0.6 and abs(sm[k + w // 2] - before) > 0.4
            reattack = (k in onset_f and k - a > w and
                        rdb[k] - np.min(rdb[max(a, k - w):k + 1]) > 3 and abs(after - before) <= 0.6
                        and np.min(rdb[max(a, k - w):k + 1]) < np.max(rdb[a:k]) - 4)
            if step or reattack:
                # cut at the steepest point near k
                if step:
                    lo_, hi_ = k - w // 2, k + w // 2
                    d = np.abs(np.diff(sm[lo_:hi_ + 1]))
                    cut = lo_ + int(np.argmax(d)) + 1 if d.size else k
                else:
                    cut = k
                emit(a, cut)
                a = cut
                k = cut + w
                continue
            k += 1
        emit(a, j)
        i = j
    return notes


def quantize(notes, bpm: float, grid: float = 0.25, start_s: Optional[float] = None) -> list:
    """Seconds -> beats on the grid. start_s (default: the first note) lands
    on beat 0. Notes never overlap; each is at least one grid step."""
    if not notes:
        return []
    t0 = notes[0]["start"] if start_s is None else start_s
    bps = bpm / 60.0
    out = []
    for nt in notes:
        b = round((nt["start"] - t0) * bps / grid) * grid
        e = round((nt["end"] - t0) * bps / grid) * grid
        out.append({**nt, "beat": round(b, 4), "length": round(max(grid, e - b), 4)})
    out.sort(key=lambda x: x["beat"])
    clean = []
    for nt in out:
        if clean and nt["beat"] <= clean[-1]["beat"] + 1e-9:
            # two notes on one grid step: keep the longer
            if nt["length"] > clean[-1]["length"]:
                clean[-1] = nt
            continue
        if clean and clean[-1]["beat"] + clean[-1]["length"] > nt["beat"]:
            clean[-1]["length"] = round(nt["beat"] - clean[-1]["beat"], 4)
        clean.append(nt)
    return clean


def detect_key_of(notes) -> dict:
    from ..theory.analysis import detect_key
    from ..bridge.base import MidiNote
    ev = [MidiNote(pitch=int(n["pitch"]), start_beat=float(n.get("beat", n.get("start", 0))),
                   length_beats=float(n.get("length", max(0.1, n.get("end", 0) - n.get("start", 0)))))
          for n in notes]
    return detect_key(ev)


def snap_to_scale(notes, tonic_pc: int, scale: str = "minor") -> list:
    pcs = SCALES[scale]
    out = []
    for nt in notes:
        m = nt.get("midi", nt["pitch"])
        cands = [p for p in range(int(m) - 2, int(m) + 3) if (p - tonic_pc) % 12 in pcs]
        p = min(cands, key=lambda c: (abs(c - m), c)) if cands else int(round(m))
        out.append({**nt, "pitch": int(p), "snapped": int(p) != int(round(m))})
    return out


# ------------------------------------------------------------ beatbox

def classify_hit(seg, sr) -> dict:
    """kick / snare / hat from the first 50 ms of a hit."""
    seg = seg * np.hanning(seg.size)
    spec = np.abs(np.fft.rfft(seg, n=4096)) ** 2
    f = np.fft.rfftfreq(4096, 1 / sr)
    tot = spec.sum() + 1e-12
    low = spec[f < 150].sum() / tot
    high = spec[f > 5000].sum() / tot
    cent = float((f * spec).sum() / tot)
    flat = float(np.exp(np.mean(np.log(spec[1:] + 1e-12))) / (np.mean(spec[1:]) + 1e-12))
    if low > 0.35 or cent < 600:
        part = "kick"
    elif high > 0.45 or cent > 4500:
        part = "hat"
    else:
        part = "snare"
    return {"part": part, "low_share": round(float(low), 3), "high_share": round(float(high), 3),
            "centroid_hz": round(cent), "flatness": round(flat, 3)}


def percussive_onsets(y, sr=SR, rise_db=9.0, floor_db=35.0, min_gap=0.06) -> list:
    """Hit onsets (samples) from three band envelopes (lows, mids, highs): a
    band jumping rise_db over its level of the last 35 ms. A quiet 'ts' right
    after a loud 'b' still shows in the highs, where a broadband onset
    detector misses it."""
    hop, nfft = 128, 1024
    f, t, Z = signal.stft(y, sr, nperseg=nfft, noverlap=nfft - hop, boundary=None, padded=False)
    P = np.abs(Z) ** 2
    cands = []
    for lo, hi in ((30, 200), (200, 5000), (5000, sr / 2)):
        e = 10 * np.log10(P[(f >= lo) & (f < hi)].sum(axis=0) + 1e-12)
        top = np.max(e)
        back = 6
        for k in range(back, len(e)):
            prev = e[k - back:k]
            r = e[k] - np.min(prev)
            if r < rise_db or e[k] < top - floor_db:
                continue
            if k + 1 < len(e) and e[k + 1] - np.min(e[k + 1 - back:k + 1]) > r:
                continue                       # the rise peaks later
            k0 = k - back + int(np.argmin(prev))
            cands.append(int(k0 * hop + nfft // 2 - hop))
    cands.sort()
    out = []
    for c in cands:
        if out and c - out[-1] < min_gap * sr:
            continue
        out.append(max(0, c))
    return out


def transcribe_beatbox(y, sr=SR) -> list:
    lb = _librosa()
    on = percussive_onsets(y, sr)
    rdb = 20 * np.log10(np.maximum(lb.feature.rms(y=y, frame_length=1024, hop_length=HOP)[0], 1e-6))
    top = np.max(rdb)
    hits = []
    for s in on:
        seg = y[s:s + int(0.05 * sr)]
        if seg.size < 256:
            continue
        lvl = rdb[min(len(rdb) - 1, s // HOP + 2)]
        if lvl < top - 45:
            continue
        c = classify_hit(seg, sr)
        c.update({"start": round(s / sr, 4),
                  "velocity": int(np.clip(70 + 1.5 * (lvl - top + 15), 45, 127))})
        hits.append(c)
    return hits


# ------------------------------------------------------------ the whole memo

def voiced_share(y, sr=SR) -> float:
    lb = _librosa()
    f0, voiced, _ = _pyin(y, sr)
    rms = lb.feature.rms(y=y, frame_length=1024, hop_length=HOP)[0][:len(voiced)]
    rdb = 20 * np.log10(np.maximum(rms, 1e-6))
    loud = rdb > np.max(rdb) - 35
    return float(np.mean(voiced[:len(loud)][loud])) if loud.any() else 0.0


def analyze(path: str, mode: str = "auto", bpm: Optional[float] = None, grid: float = 0.25,
            key: Optional[str] = None, scale: Optional[str] = None, snap: bool = True) -> dict:
    """The memo as Stem material: tempo, key, melody notes and/or drum hits
    in beats (beat 0 = the first note or hit)."""
    y = load_audio(path)
    dur = y.size / SR
    if mode == "auto":
        vs = voiced_share(y)
        mode = "melody" if vs >= 0.35 else "beatbox"
    else:
        vs = None
    out = {"file": str(path), "seconds": round(dur, 2), "mode": mode,
           "voiced_share": round(vs, 3) if vs is not None else None}
    if mode == "melody":
        raw = transcribe_melody(y)
        if not raw:
            return {**out, "error": "no sung or hummed notes found in the memo"}
        tempo = {"bpm": float(bpm), "given": True} if bpm else detect_tempo(y, SR, [n["start"] for n in raw])
        q = quantize(raw, tempo["bpm"], grid)
        k = detect_key_of(q)
        tonic = None
        if key:
            tonic = NAMES_SHARP.index(_sharp(key))
            sc = scale or "minor"
        elif k.get("detected"):
            tonic, sc = k["tonic_pitch_class"], k["scale"]
        notes = snap_to_scale(q, tonic, sc) if (snap and tonic is not None) else q
        out.update({"tempo": tempo, "key": {"key": NAMES_SHARP[tonic] if tonic is not None else None,
                                             "scale": sc if tonic is not None else None,
                                             "detected": k, "given": bool(key)},
                    "raw_notes": raw, "notes": notes,
                    "snapped": sum(1 for n in notes if n.get("snapped"))})
    elif mode == "vocal":
        hits = transcribe_vocal_perc(y)
        if not hits:
            return {**out, "error": "no sung percussion syllables found in the memo"}
        tempo = ({"bpm": float(bpm), "given": True} if bpm else
                 {"bpm": round(vocal_perc_tempo(hits) or 120.0, 2), "grid_fit_bpm": vocal_perc_tempo(hits)})
        bps = tempo["bpm"] / 60
        t0 = hits[0]["start"]
        drums = []
        for h in hits:
            b = round(round((h["start"] - t0) * bps / grid) * grid, 4)
            if drums and abs(drums[-1]["beat"] - b) < 1e-9:
                continue
            drums.append({**h, "beat": b, "length": 0.25})
        out.update({"tempo": tempo, "hits": hits, "drums": drums,
                    "counts": {p: sum(1 for d in drums if d["part"] == p) for p in VOCAL_PARTS},
                    "pitched_pons": sum(1 for d in drums if d["part"] == "pon" and d.get("pitch") is not None)})
    else:
        hits = transcribe_beatbox(y)
        if not hits:
            return {**out, "error": "no beatbox hits found in the memo"}
        tempo = {"bpm": float(bpm), "given": True} if bpm else detect_tempo(y, SR, [h["start"] for h in hits])
        bps = tempo["bpm"] / 60
        t0 = hits[0]["start"]
        drums = []
        for h in hits:
            b = round(round((h["start"] - t0) * bps / grid) * grid, 4)
            if drums and abs(drums[-1]["beat"] - b) < 1e-9 and drums[-1]["part"] == h["part"]:
                continue
            drums.append({**h, "beat": b, "pitch": PART_PITCH[h["part"]], "length": 0.25})
        out.update({"tempo": tempo, "hits": hits, "drums": drums,
                    "counts": {p: sum(1 for d in drums if d["part"] == p) for p in PART_PITCH}})
    return out



# ------------------------------------------------------------ vocal percussion
# A beatbox sung as syllables ("cha cha cha pon pon pon", "ts ka dum"): each
# syllable is a hit, sorted by how it starts. A fricative attack ("ch", "s",
# "ts", "sh", "k") puts most of its first 40 ms above 3 kHz: a "cha", played
# by shakers and hats. A plosive or nasal syllable ("p", "b", "d", "m", "n",
# "pon", "dum", "boom") starts low and stays low: a "pon", played by the low
# drums (kick, low tom, log drum). A pon sung on a steady pitch keeps it.

VOCAL_PARTS = ("cha", "pon")


def syllable_onsets(y, sr=SR, min_gap=0.09, ghost_db=20.0) -> list:
    """[(start_s, end_s, peak_db)] of the sung syllables; syllables more than
    ghost_db under the loudest are dropped as breath and room."""
    lb = _librosa()
    hop = 128
    env = lb.onset.onset_strength(y=y, sr=sr, hop_length=hop, aggregate=np.median, n_mels=64)
    on = lb.onset.onset_detect(onset_envelope=env, sr=sr, hop_length=hop, backtrack=True,
                               units="time", wait=max(1, int(min_gap * sr / hop)), delta=0.15)
    rms = lb.feature.rms(y=y, frame_length=512, hop_length=hop)[0]
    rdb = 20 * np.log10(np.maximum(rms, 1e-7))
    out = []
    ends = list(on[1:]) + [y.size / sr]
    for a, b in zip(on, ends):
        i, j = int(a * sr / hop), max(int(a * sr / hop) + 1, int(b * sr / hop))
        out.append((float(a), float(b), float(np.max(rdb[i:j]))))
    if not out:
        return []
    top = max(p for _, _, p in out)
    return [s for s in out if s[2] >= top - ghost_db]


def classify_syllable(seg, sr=SR, f0=None, voiced=None) -> dict:
    """{'part': 'cha' | 'pon', hf_attack, hf_body, low_body, centroid_hz,
    pitch (midi int or None)} for one syllable's audio."""
    n_fft = 512
    S = np.abs(np.fft.rfft(seg[: max(n_fft, int(0.04 * sr))] * 1.0, n=max(n_fft, int(0.04 * sr))))
    fa = np.fft.rfftfreq(max(n_fft, int(0.04 * sr)), 1 / sr)
    a = S ** 2
    body = seg[int(0.05 * sr):]
    if body.size < 64:
        body = seg
    B = np.abs(np.fft.rfft(body)) ** 2
    fb = np.fft.rfftfreq(body.size, 1 / sr)
    hfa = float(a[fa > 3000].sum() / max(a.sum(), 1e-12))
    hfb = float(B[fb > 3000].sum() / max(B.sum(), 1e-12))
    low = float(B[fb < 400].sum() / max(B.sum(), 1e-12))
    cen = float((B * fb).sum() / max(B.sum(), 1e-12))
    part = "cha" if (hfa >= 0.35 or hfb >= 0.30) else "pon"
    pitch = None
    if part == "pon" and f0 is not None and voiced is not None and len(f0):
        v = np.asarray(voiced, bool) & np.isfinite(f0)
        if v.mean() >= 0.4 and v.sum() >= 4:
            m = 69 + 12 * np.log2(np.asarray(f0)[v] / 440.0)
            if np.std(m) < 0.6:
                pitch = int(round(float(np.median(m))))
    return {"part": part, "hf_attack": round(hfa, 3), "hf_body": round(hfb, 3),
            "low_body": round(low, 3), "centroid_hz": round(cen), "pitch": pitch}


def transcribe_vocal_perc(y, sr=SR) -> list:
    """[{start, end, part ('cha'|'pon'), velocity, pitch, ...features}]."""
    lb = _librosa()
    syl = syllable_onsets(y, sr)
    if not syl:
        return []
    hop = 128
    f0, vf, _ = lb.pyin(y, fmin=70, fmax=600, sr=sr, frame_length=1024, hop_length=hop)
    top = max(p for _, _, p in syl)
    hits = []
    for a, b, pk in syl:
        i, j = int(a * sr), int(min(b, a + 0.4) * sr)
        fi, fj = int(a * sr / hop), int(min(b, a + 0.4) * sr / hop)
        c = classify_syllable(y[i:j], sr, f0[fi:fj], vf[fi:fj])
        vel = int(np.clip(110 + 2.2 * (pk - top), 40, 127))
        hits.append({"start": round(a, 4), "end": round(b, 4), "velocity": vel, **c})
    return hits


def vocal_perc_tempo(hits, lo=85.0, hi=135.0) -> Optional[float]:
    return tempo_from_onsets([h["start"] for h in hits], lo, hi)


def brightness_motif(hits, tonic_pc: int, scale: str = "minor", base: int = 48) -> list:
    """Pitches for the pons: the sung pitch when it was steady, else the
    pon's own brightness (its spectral centroid) mapped onto the scale's
    pentatonic, darkest pon = the tonic. Returns one midi note per pon."""
    pent = [0, 3, 5, 7, 10] if scale == "minor" else [0, 2, 4, 7, 9]
    pons = [h for h in hits if h["part"] == "pon"]
    if not pons:
        return []
    cs = np.array([h["centroid_hz"] for h in pons], float)
    rank = np.argsort(np.argsort(cs, kind="stable"), kind="stable") / max(1, len(cs) - 1)
    out = []
    for h, r in zip(pons, rank):
        if h.get("pitch") is not None:
            p = h["pitch"]
            while p < base:
                p += 12
            while p >= base + 12:
                p -= 12
            out.append(p)
            continue
        k = int(round(float(r) * (len(pent) - 1)))
        out.append(base + tonic_pc % 12 + pent[k] - (12 if base + tonic_pc % 12 + pent[k] >= base + 12 else 0))
    return out


def _sharp(name: str) -> str:
    flats = {"Db": "C#", "Eb": "D#", "Gb": "F#", "Ab": "G#", "Bb": "A#", "Cb": "B", "Fb": "E"}
    n = name.strip()
    n = n[0].upper() + n[1:]
    return flats.get(n, n)


# ------------------------------------------------------------ scoring

def match_onsets(ref, est, tol=0.05):
    """Greedy one-to-one matching of onset times within tol seconds:
    (pairs [(i_ref, j_est)], precision, recall, f1)."""
    ref, est = list(ref), list(est)
    used, pairs = set(), []
    for i, r in enumerate(ref):
        best, bd = None, tol + 1e-9
        for j, e in enumerate(est):
            if j in used:
                continue
            d = abs(e - r)
            if d <= bd:
                best, bd = j, d
        if best is not None:
            used.add(best)
            pairs.append((i, best))
    p = len(pairs) / len(est) if est else 0.0
    r = len(pairs) / len(ref) if ref else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return pairs, round(p, 3), round(r, 3), round(f, 3)
