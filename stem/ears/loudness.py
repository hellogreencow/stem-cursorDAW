"""Drop loudness without losing the punch (2026-11-06).

The master limiter's drive trades loudness for crest (peak over RMS) about
1:1 once the peak sits on the ceiling: v3's calibration moved drop 1 from
-10.78 to -10.59 LUFS and its crest from 10.62 to 10.41 dB for 0.5 dB more
drive. So the drive is searched, not guessed: every candidate is rendered and
measured on every drop, and the pick is the loudest whose quietest drop still
keeps the crest floor and whose true peak (after the lossy encode) stays
under the ceiling.
"""
from typing import List, Optional


def worst(meas: dict) -> dict:
    """One candidate's drops ({drop: {"lufs", "crest", "tp"}}) as its worst
    case: the quietest drop's LUFS, the lowest crest, the highest peak."""
    return {"lufs": min(m["lufs"] for m in meas.values()),
            "crest": min(m["crest"] for m in meas.values()),
            "tp": max(m["tp"] for m in meas.values())}


def pick_drive(history: List[dict], min_crest: float = 10.3, max_tp: float = -1.0) -> Optional[dict]:
    """The loudest measured candidate that keeps the crest floor and the
    true-peak ceiling ({"drive", "lufs", "crest", "tp"}, worst case over the
    drops); None when none does."""
    ok = [h for h in history if h["crest"] >= min_crest and h["tp"] <= max_tp]
    return max(ok, key=lambda h: h["lufs"]) if ok else None


def next_drive(history: List[dict], target_lufs: float = -10.2, min_crest: float = 10.3,
               step: float = 0.5, max_step: float = 1.5) -> Optional[float]:
    """The next drive to try, or None when the search is done. A candidate
    under the crest floor backs off (by the crest it is short, about 1:1);
    one with crest to spare and loudness short moves toward the target along
    the measured slope (LU per dB of drive; `step` until two points exist),
    never past what the spare crest allows."""
    if not history:
        return None
    h = history[-1]
    if h["crest"] < min_crest:
        back = max(0.25, min(max_step, (min_crest - h["crest"]) * 1.2))
        nxt = round(h["drive"] - back, 2)
    elif h["lufs"] >= target_lufs - 0.1:
        return None
    else:
        slope = None
        if len(history) >= 2:
            a, b = history[-2], history[-1]
            if abs(b["drive"] - a["drive"]) > 1e-6:
                slope = (b["lufs"] - a["lufs"]) / (b["drive"] - a["drive"])
        want = target_lufs - h["lufs"]
        mv = want / slope if slope and slope > 0.05 else step
        spare = h["crest"] - min_crest
        mv = max(0.25, min(max_step, mv, spare * 1.2 + 0.25))
        nxt = round(h["drive"] + mv, 2)
    if any(abs(nxt - x["drive"]) < 0.1 for x in history):
        return None
    return nxt
