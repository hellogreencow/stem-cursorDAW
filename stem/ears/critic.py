"""Turn measurements into a critique and a fix plan, the way a mix engineer
reads a meter bridge: what is wrong, where (band, time), by how much, and
the one Stem tool move that addresses it.

Pure logic over the numbers stem/ears/analysis.py produces, so it is tested
without Ardour. Roles come from track names (override with roles=).
"""
from __future__ import annotations

import math
from typing import Optional

# role of a track from its name; first match wins (kick before bass so
# "bassdrum" is a kick, lead before perc so "Log Drum" is a lead)
ROLE_WORDS = [
    ("kick", ("kick", "bd", "bassdrum", "bass drum")),
    ("bass", ("bass", "sub", "808")),
    ("vocal", ("chant", "vox", "vocal", "voice", "answer", "sing", "choir", "hum", "chop")),
    ("lead", ("lead", "hook", "log drum", "mallet", "marimba", "kalimba", "pluck", "arp",
              "melody", "motif")),
    ("pad", ("pad", "string", "atmos", "drone")),
    ("keys", ("keys", "piano", "chord", "stab", "organ", "rhodes", "ep")),
    ("tops", ("tops", "hat", "hats", "hihat", "shaker", "ride", "cymbal")),
    ("perc", ("perc", "conga", "bongo", "djembe", "drum", "tops", "hat", "shaker",
              "snare", "clap", "rim", "tom")),
    ("fx", ("riser", "fx", "sweep", "noise", "impact", "reverb", "delay")),
]

# LU each role sits under the kick, soloed through the master (a K-weighted
# meter reads a sub low). afro_house is the balance measured on the
# 2026-11-03 afro house mix on stock Ardour 9.8 (examples/afro_house_track.py).
BALANCE = {
    "afro_house": {"kick": 0.0, "bass": -2.0, "perc": -3.0, "tops": -5.0, "vocal": -5.0, "lead": -6.0,
                   "pad": -9.0, "keys": -7.0},
    "default": {"kick": 0.0, "bass": -2.0, "perc": -4.0, "tops": -6.0, "vocal": -4.0, "lead": -5.0,
                "pad": -8.0, "keys": -6.0},
    # a song (track_from_idea structure="hit", 2026-11-04): the lead hook and the vocal sit on
    # top, the chords and the groove under them
    "hit": {"kick": 0.0, "bass": -2.0, "perc": -5.0, "tops": -7.0, "vocal": -1.5, "lead": -2.0,
            "pad": -9.0, "keys": -7.0},
    # the dark drop (structure="hit", mood="dark", 2026-11-07): the kick and the bass carry it,
    # the chops' hook sits under them, chords and pad further down, hats a texture
    # (bass at -2.5 LU measured no more crest and a brighter drop 1, live 2026-11-07)
    "dark": {"kick": 0.0, "bass": -1.0, "perc": -6.0, "tops": -10.0, "vocal": -4.0, "lead": -6.0,
             "pad": -11.0, "keys": -7.0},
    # the warm palette (mood="deep", 2026-11-09): kick and bass carry it; the one pad is the
    # whole harmony, so it sits closer than the dark drop's; the hook under it; the shaker a texture
    "deep": {"kick": 0.0, "bass": -1.5, "perc": -6.0, "tops": -10.0, "vocal": -6.0, "lead": -7.0,
             "pad": -8.0, "keys": -8.0},
}
BALANCE_TOLERANCE_LU = 2.5

TARGETS = {
    "true_peak_max_dbtp": -1.0,
    "low_side_max_db": -20.0,      # side vs mid under 150 Hz
    "dip_min_db": 3.0,             # bass dip on kick hits (sidechain working)
    "clash_max_db": -6.0,          # bass vs kick energy 40-120 Hz on the hit
    "mask_margin_db": 1.5,         # masker over target in the target's key band
    "harsh_max_db": -12.0,         # 2-5 kHz share of the whole mix (median)
}

LOUDNESS_TARGET = {"afro_house": -13.5, "hit": -9.5, "dark": -10.0, "deep": -10.0, "default": -13.0}


def role_of(name: str) -> str:
    n = name.casefold()
    words = set(n.replace("-", " ").replace("_", " ").split())
    for role, keys in ROLE_WORDS:
        for k in keys:
            if (" " in k and k in n) or k in words or (len(k) > 3 and k in n):
                return role
    return "other"


def mmss(s: Optional[float]) -> str:
    if s is None:
        return "?"
    s = max(0.0, float(s))
    return f"{int(s // 60)}:{int(round(s % 60)):02d}" if round(s % 60) < 60 else f"{int(s // 60) + 1}:00"


def hz(f: float) -> str:
    return f"{f / 1000:.1f} kHz" if f >= 1000 else f"{f:.0f} Hz"


def style_key(style: Optional[str]) -> str:
    s = (style or "").casefold().replace(" ", "_").replace("-", "_")
    return s if s in BALANCE else "default"


def critique(report: dict, style: Optional[str] = None) -> list:
    """Findings from a listen() report: each {kind, severity, track?,
    message, fix?}. severity is in rough dB-over-target units; fix is a
    plan step {action, ...} that apply_fix turns into Stem tool calls."""
    sk = style_key(style)
    out = []
    names = report.get("names") or {}

    def N(t):
        return names.get(t, t)
    mix = report.get("mix") or {}
    if mix.get("integrated_lufs") is None or not math.isfinite(mix["integrated_lufs"]) \
            or mix["integrated_lufs"] < -70:
        return [{"kind": "silence", "severity": 0.0, "fix": None,
                 "message": "this stretch is silent: nothing to mix (is the range right, is anything muted?)"}]
    tracks = report.get("tracks") or {}
    roles = report.get("roles") or {}

    # parts that still cover a vocal or lead (within 3 dB)
    maskers = {m["masker"] for m in report.get("masking") or []
               if (m.get("margin_db") if m.get("masked") else m.get("worst_margin_db") or -99) > -3}

    # --- balance against the kick
    kick = next((t for t, r in roles.items() if r == "kick" and t in tracks
                 and tracks[t].get("audible")), None)
    if kick:
        # level, not tone: the part's loudness below 2 kHz when the listen
        # measured it (body_lufs), so a cut of its top end is not undone here
        # (a part with no body, hats or shakers, is measured whole: its body
        # sits more than 10 LU under its loudness)
        lvl = lambda m: m["body_lufs"] if m.get("body_lufs") is not None \
            and m["body_lufs"] >= m["integrated_lufs"] - 10 else m["integrated_lufs"]
        ref = lvl(tracks[kick])
        for t, m in tracks.items():
            r = roles.get(t)
            want = BALANCE[sk].get(r)
            if t == kick or want is None or not m.get("audible"):
                continue
            rel = lvl(m) - ref
            delta = rel - want
            if delta < 0 and t in maskers:
                # never bring a part back up into what it was cut for masking
                continue
            if abs(delta) > BALANCE_TOLERANCE_LU:
                move = -max(-6.0, min(6.0, delta))
                out.append({
                    "kind": "balance", "track": t, "severity": round(abs(delta) - BALANCE_TOLERANCE_LU, 2),
                    "measured": round(rel, 1), "target": want,
                    "message": f"{N(t)} sits {rel:+.1f} LU vs the kick (target {want:+.0f}) "
                               f"→ {'pull it down' if move < 0 else 'bring it up'} {abs(move):.1f} dB",
                    "fix": {"action": "level", "track": t, "delta_db": round(move, 1)}})

    # --- masking
    for m in report.get("masking") or []:
        if not m.get("masked") or m["margin_db"] <= TARGETS["mask_margin_db"]:
            continue
        cut = -round(min(6.0, max(2.0, m["margin_db"] / 2 + 1.5)), 1)
        bw = round(min(2.5, max(0.7, m["octaves"])), 2)
        span = m.get("span_s")
        where = f" at {mmss(span[0])}–{mmss(span[1])}" if span else ""
        out.append({
            "kind": "masking", "track": m["masker"], "target": m["target"],
            "severity": round(min(8.0, m["margin_db"]) * 0.6, 2),
            "message": f"{N(m['masker'])} masks {N(m['target'])} {hz(m['band_hz'][0])}–{hz(m['band_hz'][1])} "
                       f"by {m['margin_db']:+.1f} dB{where} → {cut:.1f} dB bell at {hz(m['centre_hz'])} "
                       f"on {N(m['masker'])}",
            "fix": {"action": "bell", "track": m["masker"], "freq_hz": m["centre_hz"],
                    "gain_db": cut, "bandwidth_oct": bw}})

    # --- kick vs bass
    kb = report.get("kick_bass")
    if kb and kb.get("dip_db") is not None:
        if kb["dip_db"] < TARGETS["dip_min_db"]:
            out.append({
                "kind": "sidechain", "track": kb["bass"],
                "severity": round(TARGETS["dip_min_db"] - kb["dip_db"], 2),
                "message": f"{N(kb['bass'])} barely moves on {N(kb['kick'])} hits (dips {kb['dip_db']:.1f} dB, "
                           f"want ≥{TARGETS['dip_min_db']:.0f}) → sidechain pump on {N(kb['bass'])} from {N(kb['kick'])}",
                "fix": {"action": "pump", "track": kb["bass"], "kick": kb["kick"]}})
        if kb.get("clash_db") is not None and kb["clash_db"] > TARGETS["clash_max_db"]:
            f0 = kb.get("kick_hz") or 55
            out.append({
                "kind": "clash", "track": kb["bass"],
                "severity": round((kb["clash_db"] - TARGETS["clash_max_db"]) * 0.5, 2),
                "message": f"{N(kb['bass'])} fights {N(kb['kick'])} at 40–120 Hz on the hit "
                           f"({kb['clash_db']:+.1f} dB vs the kick, want ≤{TARGETS['clash_max_db']:.0f}) "
                           f"→ -3 dB bell at {hz(f0)} on {N(kb['bass'])}",
                "fix": {"action": "bell", "track": kb["bass"], "freq_hz": f0, "gain_db": -3.0,
                        "bandwidth_oct": 0.8, "only_if_pumped": True}})

    # --- low end mono
    le = (mix.get("low_end") or {}).get("side_to_mid_db")
    if le is not None and le > TARGETS["low_side_max_db"]:
        # the part putting the most side energy under 150 Hz (absolute), if
        # its own lows are wide too
        culprit, worst, most = None, -999, -999
        for t, m in tracks.items():
            lm = m.get("low_end") or {}
            s, p = lm.get("side_to_mid_db"), lm.get("side_power_db", -999)
            if m.get("audible") and s is not None and s > TARGETS["low_side_max_db"] and p > most:
                culprit, worst, most = t, s, p
        fix = {"action": "mono_lows", "track": culprit} if culprit else None
        out.append({
            "kind": "low_mono", "track": culprit,
            "severity": round((le - TARGETS["low_side_max_db"]) * 0.3, 2),
            "message": f"lows aren't mono: side is {le:.1f} dB vs mid under 150 Hz (want ≤{TARGETS['low_side_max_db']:.0f})"
                       + (f"; widest low end is {N(culprit)} ({worst:.1f} dB) → mono {N(culprit)}" if culprit else ""),
            "fix": fix})

    # --- harshness
    h = mix.get("harsh_2_5k_db")
    if h is not None and h > TARGETS["harsh_max_db"]:
        culprit = max(((t, m.get("presence_power_db", -999)) for t, m in tracks.items()
                       if m.get("audible")), key=lambda kv: kv[1], default=(None, 0))[0]
        out.append({
            "kind": "harsh", "track": culprit, "severity": round(h - TARGETS["harsh_max_db"], 2),
            "message": f"harsh: 2–5 kHz is {h:.1f} dB of the mix (want ≤{TARGETS['harsh_max_db']:.0f})"
                       + (f", most of it from {N(culprit)} → -2.5 dB bell at 3.2 kHz on {N(culprit)}" if culprit else ""),
            "fix": {"action": "bell", "track": culprit, "freq_hz": 3200, "gain_db": -2.5,
                    "bandwidth_oct": 1.2} if culprit else None})

    # --- true peak
    tp = mix.get("true_peak_dbtp")
    if tp is not None and tp > TARGETS["true_peak_max_dbtp"]:
        out.append({
            "kind": "true_peak", "track": "Master", "severity": round((tp - TARGETS["true_peak_max_dbtp"]) * 2, 2),
            "message": f"true peak {tp:+.1f} dBTP (want ≤{TARGETS['true_peak_max_dbtp']:.0f}) → lower the master ceiling",
            "fix": {"action": "ceiling", "delta_db": -round(tp - TARGETS['true_peak_max_dbtp'] + 0.3, 1)}})

    # --- notes without a fix: loudness and dynamics
    lt = LOUDNESS_TARGET.get(sk, LOUDNESS_TARGET["default"])
    il = mix.get("integrated_lufs")
    if il is not None and abs(il - lt) > 3:
        out.append({"kind": "loudness", "severity": 0.0,
                    "message": f"loudness {il:.1f} LUFS here, {il - lt:+.1f} LU off a {lt:.1f} {sk} reference "
                               f"(note only: master drive is a mastering call)", "fix": None})
    if tp is not None and il is not None and tp - il < 7:
        out.append({"kind": "dynamics", "severity": 0.0,
                    "message": f"peak-to-loudness {tp - il:.1f} dB: squashed (crest {mix.get('crest_db')} dB)",
                    "fix": None})
    out.sort(key=lambda f: -f["severity"])
    return dedupe_bells(out)


def dedupe_bells(findings: list) -> list:
    """Two bells for the same track within half an octave in one round are
    one move: keep the worst finding's bell (its message names both)."""
    kept, out = [], []
    for f in findings:
        fx = f.get("fix") or {}
        if fx.get("action") == "bell":
            twin = next((k for k in kept if k["fix"]["track"] == fx["track"]
                         and abs(math.log2(k["fix"]["freq_hz"] / fx["freq_hz"])) < 0.5), None)
            if twin is not None:
                f = dict(f, fix=None, merged_into=twin["message"])
            else:
                kept.append(f)
        out.append(f)
    return out


def score(findings: list) -> float:
    return round(sum(f["severity"] for f in findings), 2)


def summary_numbers(report: dict) -> dict:
    """The few numbers that tell rounds apart."""
    mix = report.get("mix") or {}
    kb = report.get("kick_bass") or {}
    out = {"lufs": mix.get("integrated_lufs"), "true_peak": mix.get("true_peak_dbtp"),
           "low_side_db": (mix.get("low_end") or {}).get("side_to_mid_db"),
           "harsh_db": mix.get("harsh_2_5k_db"),
           "bass_dip_db": kb.get("dip_db"), "kick_bass_clash_db": kb.get("clash_db")}
    for m in report.get("masking") or []:
        nm = report.get("names") or {}
        out[f"{nm.get(m['masker'], m['masker'])}>{nm.get(m['target'], m['target'])}_db"] = m.get("margin_db") if m.get("masked") else m.get("worst_margin_db")
    roles = report.get("roles") or {}
    kick = next((t for t, r in roles.items() if r == "kick"), None)
    tr = report.get("tracks") or {}
    if kick in tr:
        for t, m in tr.items():
            if t != kick and m.get("audible"):
                out[f"{(report.get('names') or {}).get(t, t)}_vs_kick_lu"] = round(m["integrated_lufs"] - tr[kick]["integrated_lufs"], 1)
    return out
