"""Stem's ears: listen to the live session and fix the mix by ear.

* ``add_eq``  — bells and shelves on a track with ACE EQ (Ardour's own EQ).
* ``listen``  — render a beat range through Ardour's export (the whole mix,
  a solo'd set, and each part alone), measure it with real DSP
  (stem/ears/analysis.py) and return a critique a mix engineer would give:
  per-section loudness and the short-term curve, true peak, spectral
  balance, masking between parts (band, dB, when), kick vs bass on every
  hit, sidechain dip, low-end mono, harshness, crest/loudness range.
* ``auto_mix`` — closed loop: listen → critique → fix with Stem's own tools
  (set_track_gain / write_automation, add_eq, add_sidechain_pump,
  add_effect + set_plugin_parameter, the master limiter) → listen again,
  until the targets are met or the rounds run out. A round that measures
  worse than the one before is taken back. Everything it changed is ONE
  undo: ``undo`` with the action_id it returns.

Renders go to ~/.stem/ears (STEM_RENDER_DIR overrides; with Ardour in a
chroot the folder must resolve to the same place on both sides).
"""
from __future__ import annotations

import math
import os
import time
from pathlib import Path
from typing import Dict, List, Literal, Optional, Union

import numpy as np
from pydantic import BaseModel, Field, model_validator

from .core import registry
from ..ears import analysis as A
from ..ears import critic as C

GAIN_SILENCE_DB = -90.0
GAIN_MAX_DB = 6.0
KICK_PITCHES = (35, 36)
EQ_ID = "urn:ardour:a-eq"
BALANCE_ID = "http://gareus.org/oss/lv2/balance"
LIMITER_NAMES = ("x42-dpl", "Digital Peak Limiter")


def _ok(r) -> bool:
    return isinstance(r, dict) and not r.get("error")


def _ids(r) -> list:
    if not isinstance(r, dict):
        return [r] if isinstance(r, str) and r else []
    ids = r.get("action_ids") or ([r["action_id"]] if r.get("action_id") else [])
    return [i for i in ids if i]


# ================================================================ add_eq

class EqBand(BaseModel):
    kind: Literal["bell", "low_shelf", "high_shelf"] = "bell"
    freq_hz: float = Field(ge=20, le=20000)
    gain_db: float = Field(ge=-20, le=20, description="Cut (negative) or boost")
    bandwidth_oct: float = Field(default=1.0, ge=0.1, le=4,
                                 description="Bell width in octaves (ACE EQ 'Bandwidth')")


class AddEqArgs(BaseModel):
    track_id: str = Field(description="Track or bus id from get_session_overview")
    bands: List[EqBand] = Field(min_length=1, max_length=6)
    reuse: bool = Field(default=True, description=(
        "Use the ACE EQ already on the track when there is one: a bell within "
        "a third of an octave of an existing band replaces that band, "
        "otherwise it takes a free section"))


def _eq_on(ctx, track_id):
    for p in ctx.bridge.get_plugins(track_id).get("plugins") or []:
        if p.get("id") == EQ_ID or p.get("name") == "ACE EQ":
            return p["index"]
    return None


def _params(ctx, track_id, index) -> dict:
    p = ctx.bridge.get_plugins(track_id, index, True)["plugins"][0]
    return {q["name"]: q.get("value") for q in p.get("parameters") or []}


def eq_section_for(params: dict, band: EqBand) -> str:
    """Which ACE EQ section a band goes in: L / H for shelves, 1-4 for bells
    (an enabled bell near the frequency first, then a free one, then the
    gentlest)."""
    if band.kind == "low_shelf":
        return "L"
    if band.kind == "high_shelf":
        return "H"
    near, free = None, None
    for s in "1234":
        on = (params.get(f"Filter {s}") or 0) >= 0.5 and abs(params.get(f"Gain {s}") or 0) > 1e-3
        f = params.get(f"Frequency {s}") or 1000
        if on and abs(math.log2(band.freq_hz / f)) <= 1 / 3 and near is None:
            near = s
        if not on and free is None:
            free = s
    if near:
        return near
    if free:
        return free
    return min("1234", key=lambda s: abs(params.get(f"Gain {s}") or 0))


@registry.register(
    "add_eq",
    "EQ a track or bus with ACE EQ (Ardour's own 4-bell + 2-shelf EQ): cut "
    "the band where one part masks another, tame harshness, carve the kick's "
    "room out of the bass. Bells with a width in octaves, low and high "
    "shelves. Reuses the track's ACE EQ (a bell near an existing band "
    "replaces it). Undoable as one step (the first action_id).",
    AddEqArgs, mutates=True)
def add_eq(args, ctx):
    actions, applied = [], []
    try:
        idx = _eq_on(ctx, args.track_id) if args.reuse else None
        if idx is None:
            r = ctx.bridge.add_effect(args.track_id, EQ_ID)
            actions.append(r["action_id"])
            idx = (r.get("plugin") or {}).get("index")
            if idx is None:
                idx = _eq_on(ctx, args.track_id)
        params = _params(ctx, args.track_id, idx)
        for band in args.bands:
            s = eq_section_for(params, band)
            sets = {f"Frequency {s}": band.freq_hz, f"Gain {s}": band.gain_db, f"Filter {s}": 1}
            if s in "1234":
                sets[f"Bandwidth {s}"] = band.bandwidth_oct
            before = {k: params.get(k) for k in sets}
            for k, v in sets.items():
                if params.get(k) is not None and abs(float(params[k]) - float(v)) < 1e-6:
                    continue
                r = ctx.bridge.set_plugin_parameter(args.track_id, idx, k, v)
                actions.append(r["action_id"])
                params[k] = v
            if (params.get("Enable") or 0) < 0.5:
                r = ctx.bridge.set_plugin_parameter(args.track_id, idx, "Enable", 1)
                actions.append(r["action_id"])
                params["Enable"] = 1
            applied.append({"section": s, "kind": band.kind, "freq_hz": band.freq_hz,
                            "gain_db": band.gain_db,
                            **({"bandwidth_oct": band.bandwidth_oct} if s in "1234" else {}),
                            "replaced": {k: v for k, v in before.items() if v is not None}})
    except Exception as e:
        out = {"error": f"add_eq on {args.track_id}: {e}"}
        if actions:
            out["action_id"] = actions[0]
            out["action_ids"] = actions
        return out
    out = {"track_id": args.track_id, "plugin": "ACE EQ", "plugin_index": idx, "bands": applied}
    if actions:
        out["action_id"] = actions[0]
        if len(actions) > 1:
            out["action_ids"] = actions
    else:
        out["noop"] = True
    return out


# ================================================================ listen

def render_dir(folder: Optional[str] = None) -> Path:
    d = Path(folder or os.environ.get("STEM_RENDER_DIR") or (Path.home() / ".stem" / "ears"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _bpm(ov) -> float:
    return float(getattr(ov, "tempo", 120.0) or 120.0)


def _track_names(ov) -> list:
    return [t.track_id for t in ov.tracks]


def _kick_hits(ctx, kick, start_beat, end_beat, spb):
    try:
        notes = ctx.bridge.get_midi_notes(kick)
    except Exception:
        return None
    hits = sorted({round(n.start_beat, 4) for n in notes
                   if n.pitch in KICK_PITCHES and start_beat <= n.start_beat < end_beat})
    return [(b - start_beat) * spb for b in hits] if hits else None


def _kick_hz(x, sr):
    from scipy import signal as S
    m = A.as2d(x).mean(axis=1)
    f, P = S.welch(m, sr, nperseg=min(16384, max(256, m.size)))
    sel = (f >= 40) & (f <= 120)
    return float(round(f[sel][np.argmax(P[sel])])) if sel.any() and P[sel].max() > 0 else 55.0


def _track_metrics(x, sr) -> dict:
    il = A.integrated_lufs(x, sr)
    bands = A.band_levels(x, sr)
    from scipy import signal as S
    m = A.as2d(x).mean(axis=1)
    f, P = S.welch(m, sr, nperseg=min(8192, max(256, m.size)))
    pres = float(A.db(P[(f >= 2000) & (f < 5000)].sum()))
    return {"integrated_lufs": round(il, 2) if math.isfinite(il) else -120.0,
            "audible": bool(math.isfinite(il) and il > -60),
            "true_peak_dbtp": round(A.true_peak_db(x, sr), 2),
            "bands_db": bands,
            "low_share_db": round(float(A.db(10 ** (bands["sub"] / 10) + 10 ** (bands["bass"] / 10))), 2),
            "presence_power_db": round(pres, 2),
            "body_lufs": body_lufs(x, sr),
            "band_pow": [float(v) for v in _band_pow(x, sr)],
            "low_end": A.low_mono(x, sr)}


#: the balance rules measure a part's level below this (2026-11-05): a tone
#: cut above it (the fizz the reference says is too much) leaves the part's
#: level where the balance put it, so level and tone stop fighting
BODY_HZ = 2000.0


def body_lufs(x, sr, hz: float = BODY_HZ) -> float:
    """Integrated loudness of the part low-passed at `hz` (its level without
    its top end), -120 when silent."""
    from scipy import signal as S
    sos = S.butter(4, hz, "lowpass", fs=sr, output="sos")
    y = S.sosfilt(sos, A.as2d(x), axis=0)
    v = A.integrated_lufs(y, sr)
    return round(v, 2) if math.isfinite(v) else -120.0


def _band_pow(x, sr):
    from stem.ears import reference as R
    return R.band_power(x, sr)[0]


def _plays_in(ctx, track, start_beat, end_beat) -> bool:
    """Whether a track has a region over the range (True when unreadable)."""
    try:
        regs = ctx.bridge.get_regions(track)
    except Exception:
        return True
    for r in regs or []:
        a = r.get("position_beat") if isinstance(r, dict) else getattr(r, "position_beat", None)
        ln = r.get("length_beats") if isinstance(r, dict) else getattr(r, "length_beats", None)
        if a is None or ln is None:
            return True
        if a < end_beat and a + ln > start_beat and not (r.get("muted") if isinstance(r, dict) else False):
            return True
    return False


def pick_tracks(names, roles, limit=8) -> list:
    order = ["kick", "bass", "vocal", "lead", "pad", "keys", "perc", "tops"]
    out = []
    for r in order:
        for n in names:
            if roles.get(n) == r and n not in out:
                out.append(n)
    return out[:limit]


def do_listen(ctx, start_beat: float, end_beat: float, tracks="auto", solo=None,
              style=None, roles=None, folder=None, tag="listen", keep_audio=False) -> dict:
    """The whole listen pass; returns the report (and the audio when asked)."""
    ov = ctx.bridge.get_session_overview()
    bpm = _bpm(ov)
    spb = 60.0 / bpm
    t0 = start_beat * spb
    names = _track_names(ov)
    label = {t.track_id: t.name for t in ov.tracks}
    rolemap = {n: (roles or {}).get(n) or (roles or {}).get(label.get(n, n)) or C.role_of(label.get(n, n))
               for n in names}
    d = render_dir(folder)
    timing = {}
    t = time.time()
    r = ctx.bridge.render_audio(start_beat, end_beat, str(d), f"{tag}_mix", solo=solo)
    timing["mix_s"] = round(time.time() - t, 1)
    x, sr = A.load(r["file"])
    report = {"range_beats": [start_beat, end_beat],
              "range_s": [round(t0, 2), round(end_beat * spb, 2)],
              "range_mmss": [C.mmss(t0), C.mmss(end_beat * spb)],
              "bpm": bpm, "solo": solo, "files": {"mix": r["file"]},
              "mix": A.mix_report(x, sr, t0), "roles": {}}
    audio = {"mix": x}
    if tracks == "auto":
        pool = [n for n in names if (not solo or n in solo)
                and _plays_in(ctx, n, start_beat, end_beat)]
        tracks = pick_tracks(pool, rolemap)
    tracks = list(tracks or [])
    report["roles"] = {n: rolemap.get(n, "other") for n in tracks}
    report["names"] = {n: label.get(n, n) for n in tracks}
    per = {}
    t = time.time()
    for n in tracks:
        rr = ctx.bridge.render_audio(start_beat, end_beat, str(d),
                                     f"{tag}_solo_{label.get(n, n).replace(' ', '_').replace('/', '_')}", solo=[n])
        xs, _ = A.load(rr["file"])
        audio[n] = xs
        per[n] = _track_metrics(xs, sr)
        report["files"][n] = rr["file"]
    timing["solos_s"] = round(time.time() - t, 1)
    report["tracks"] = per
    aud = [n for n in tracks if per[n]["audible"]]
    # kick vs bass on every hit
    kick = next((n for n in aud if rolemap[n] == "kick"), None)
    bass = next((n for n in aud if rolemap[n] == "bass"), None)
    if kick and bass:
        hits = _kick_hits(ctx, kick, start_beat, end_beat, spb)
        source = "midi"
        if not hits:
            hits, source = A.onsets(audio[kick], sr), "audio onsets"
        kb = A.kick_bass(audio[kick], audio[bass], sr, hits, spb)
        kb.update({"kick": kick, "bass": bass, "hits_from": source,
                   "kick_hz": _kick_hz(audio[kick], sr)})
        report["kick_bass"] = kb
    # masking: who covers the vocals and leads
    masks = []
    targets = [n for n in aud if rolemap[n] in ("vocal", "lead")]
    for tg in targets:
        for mk in aud:
            if mk == tg or rolemap[mk] not in ("pad", "keys", "lead", "vocal"):
                continue
            m = A.masking(audio[tg], audio[mk], sr, t0=t0)
            if m is None:
                continue
            m.update({"target": tg, "masker": mk})
            masks.append(m)
    report["masking"] = masks
    report["timing"] = timing
    report["findings"] = C.critique(report, style)
    report["critique"] = [f["message"] for f in report["findings"]]
    report["score"] = C.score(report["findings"])
    report["numbers"] = C.summary_numbers(report)
    if keep_audio:
        report["_audio"] = (audio, sr)
    return report


class ListenArgs(BaseModel):
    start_beat: float = Field(default=0.0, ge=0)
    end_beat: float = Field(gt=0, description="End of the stretch to listen to (session beat)")
    tracks: Union[Literal["auto"], List[str]] = Field(default="auto", description=(
        "Parts to also hear alone (one render each) for balance, masking and "
        "kick-vs-bass: 'auto' picks kick, bass, vocals, leads, pad, keys, "
        "perc by name; [] listens to the mix only"))
    solo: Optional[List[str]] = Field(default=None, description=(
        "Listen to only these tracks together (a solo'd set) instead of the mix"))
    style: Optional[str] = Field(default=None, description="Style for targets, e.g. 'afro house'")
    roles: Optional[Dict[str, str]] = Field(default=None, description=(
        "Override a track's role: kick, bass, vocal, lead, pad, keys, perc, fx"))

    @model_validator(mode="after")
    def _order(self):
        if self.end_beat <= self.start_beat:
            raise ValueError("end_beat must be after start_beat")
        return self


def _public(report: dict) -> dict:
    r = {k: v for k, v in report.items() if not k.startswith("_")}
    mix = dict(r.get("mix") or {})
    st = mix.pop("short_term", [])
    # the short-term curve thinned to every 2 s
    mix["short_term_lufs"] = [p for i, p in enumerate(st) if i % 2 == 0]
    r["mix"] = mix
    r["findings"] = [{k: v for k, v in f.items() if k != "fix"} | ({"suggest": f["fix"]} if f.get("fix") else {})
                     for f in r.get("findings") or []]
    return r


@registry.register(
    "listen",
    "Listen to the mix: render a stretch of the live session through "
    "Ardour's own export (and each main part alone) and measure it with real "
    "DSP — integrated and short-term loudness (EBU R128), true peak, "
    "spectral balance, which part masks which (band, dB, when), kick vs bass "
    "on every hit and whether the sidechain dips, low-end mono, harshness "
    "2–5 kHz, crest and loudness range — then say what a mix engineer would: "
    "'Pad masks Chant 300–600 Hz by +7 dB at 1:03–1:35 → -4 dB bell at "
    "420 Hz on Pad'. Changes nothing. auto_mix acts on it.",
    ListenArgs)
def listen(args, ctx):
    try:
        rep = do_listen(ctx, args.start_beat, args.end_beat, args.tracks, args.solo,
                        args.style, args.roles, tag="listen")
    except NotImplementedError as e:
        return {"error": str(e)}
    except Exception as e:
        return {"error": f"listen failed: {e}"}
    return _public(rep)


# ================================================================ fixes

def _gain_db(ctx, track):
    ov = ctx.bridge.get_session_overview()
    for t in ov.tracks:
        if t.track_id == track:
            return float(t.gain_db)
    for b in ov.buses or []:
        if b.get("bus_id") == track:
            return float(b.get("gain_db") or 0)
    return 0.0


def apply_fix(ctx, fix: dict, state: dict, scope_end: float) -> dict:
    """Carry out one plan step with Stem's own tools (registry.execute, so
    every move is validated, verified and journaled like any other call).
    Returns {ok, calls: [(tool, args, result)], note}."""
    calls = []

    def call(tool, **kw):
        r = registry.execute(tool, kw, ctx)
        calls.append((tool, kw, r))
        return r

    a = fix["action"]
    tr = fix.get("track")
    note = ""
    if a == "level":
        auto = {}
        try:
            auto = ctx.bridge.get_automation(tr).get("gain") or {}
        except Exception:
            pass
        pts = auto.get("points") or []
        if pts and auto.get("mode") == "play":
            new = [{"beat": p["beat"], "value": p["value"] if p["value"] <= GAIN_SILENCE_DB
                    else round(min(GAIN_MAX_DB, max(-80.0, p["value"] + fix["delta_db"])), 2)}
                   for p in pts]
            call("write_automation", track_id=tr, parameter="gain", points=new, clear="all")
            note = f"its gain curve {fix['delta_db']:+.1f} dB"
        else:
            g = round(min(GAIN_MAX_DB, max(-60.0, _gain_db(ctx, tr) + fix["delta_db"])), 2)
            call("set_track_gain", track_id=tr, gain_db=g)
            note = f"fader to {g:+.1f} dB"
    elif a == "bell":
        if fix.get("only_if_pumped") and tr not in state.get("pumped", {}):
            return {"ok": False, "calls": [], "note": "skipped: pump it first"}
        key = (tr, round(math.log2(fix["freq_hz"]) * 3))
        prev = state.setdefault("bells", {}).get(key, 0.0)
        g = round(max(-9.0, prev + fix["gain_db"]), 1)
        if g == prev:
            return {"ok": False, "calls": [], "note": f"bell at {C.hz(fix['freq_hz'])} already at -9 dB"}
        state["bells"][key] = g
        call("add_eq", track_id=tr, bands=[{"kind": "bell", "freq_hz": fix["freq_hz"],
                                            "gain_db": g, "bandwidth_oct": fix.get("bandwidth_oct", 1.0)}])
        note = f"bell {g:+.1f} dB at {C.hz(fix['freq_hz'])}"
    elif a == "pump":
        depth = state.setdefault("pumped", {}).get(tr)
        depth = 6.0 if depth is None else depth + 3.0
        if depth > 12:
            return {"ok": False, "calls": [], "note": "pump already at 12 dB"}
        call("add_sidechain_pump", track_id=tr, kick_track_id=fix["kick"], start_beat=0,
             end_beat=max(scope_end, 1.0), depth_db=depth, release_beats=0.5)
        state["pumped"][tr] = depth
        note = f"ducks {depth:g} dB on every {state.get('names', {}).get(fix['kick'], fix['kick'])} hit"
    elif a == "mono_lows":
        chain = ctx.bridge.get_plugins(tr).get("plugins") or []
        if not any(p.get("id") == BALANCE_ID for p in chain):
            call("add_effect", track_id=tr, effect_id=BALANCE_ID)
        call("set_plugin_parameter", track_id=tr, plugin="Stereo Balance Control",
             parameter="Channel Assignment", value=4)
        note = "Stereo Balance Control to mono"
    elif a == "ceiling":
        chain = ctx.bridge.get_plugins("Master").get("plugins") or []
        lim = next((p for p in chain if any(s in (p.get("name") or "") for s in LIMITER_NAMES)), None)
        if not lim:
            return {"ok": False, "calls": [], "note": "no limiter on the master (add_master_chain)"}
        cur = _params(ctx, "Master", lim["index"]).get("Threshold", -1.0)
        v = round(max(-10.0, cur + fix["delta_db"]), 2)
        call("set_plugin_parameter", track_id="Master", plugin=lim["index"], parameter="Threshold", value=v)
        note = f"limiter ceiling {cur:+.1f} → {v:+.1f} dB"
    else:
        return {"ok": False, "calls": [], "note": f"no fix for {a}"}
    ok = all(_ok(r) for _, _, r in calls) and bool(calls)
    return {"ok": ok, "calls": calls, "note": note,
            "errors": [r.get("error") for _, _, r in calls if not _ok(r)]}


def _fix_key(fix: dict):
    return (fix.get("action"), fix.get("track"))


def _session_end_beat(ctx) -> float:
    end = 0.0
    try:
        for m in ctx.bridge.get_session_overview().markers or []:
            b = m.get("beat") if isinstance(m, dict) else None
            if b:
                end = max(end, float(b))
    except Exception:
        pass
    return end


class AutoMixArgs(BaseModel):
    start_beat: float = Field(default=0.0, ge=0)
    end_beat: float = Field(gt=0, description="End of the stretch to listen to")
    max_rounds: int = Field(default=4, ge=1, le=8)
    tracks: Union[Literal["auto"], List[str]] = Field(default="auto")
    style: Optional[str] = Field(default=None)
    roles: Optional[Dict[str, str]] = Field(default=None)
    fixes_per_round: int = Field(default=4, ge=1, le=10,
                                 description="At most this many moves per round, worst first")
    song_end_beat: Optional[float] = Field(default=None, description=(
        "Where a sidechain pump added as a fix stops (default: the last "
        "marker or end_beat, whichever is later)"))
    reference: Optional[str] = Field(default=None, description=(
        "After the balance rounds, match the mix's tonal balance to a reference "
        "target (e.g. 'house_drop': the measured drop of released house records, "
        "stem/data/tonal_targets) with a mastering EQ on the master, kept only "
        "when the measured distance to the reference drops"))
    tonal_source: bool = Field(default=True, description=(
        "With a reference: take a region's excess out of the parts that carry it "
        "(track EQ cuts from their solo renders) before any master EQ"))
    tonal_master: bool = Field(default=True, description=(
        "With a reference: after the source cuts, try a mastering EQ on the master "
        "for what is left (kept only when it brings the mix closer)"))
    tonal_amount: float = Field(default=0.7, ge=0.1, le=1.0,
                                description="How much of the measured tonal gap one EQ pass closes")
    tonal_spans: Optional[List[List[float]]] = Field(default=None, description=(
        "More stretches ([start_beat, end_beat] each) whose renders join the source "
        "tone pass, so a part that plays only there (keys under the start of a drop) "
        "is measured and cut too; default only start_beat..end_beat"))

    @model_validator(mode="after")
    def _spans(self):
        for s in self.tonal_spans or []:
            if len(s) != 2 or s[1] <= s[0] or s[0] < 0:
                raise ValueError("each tonal span is [start_beat, end_beat] with end after start")
        return self

    @model_validator(mode="after")
    def _order(self):
        if self.end_beat <= self.start_beat:
            raise ValueError("end_beat must be after start_beat")
        return self


def do_auto_mix(ctx, a: AutoMixArgs, on_round=None) -> dict:
    """The loop. on_round(event: dict) is called after every listen and every
    fix, so a caller can show progress (the demo's captions)."""
    scope_end = a.song_end_beat or max(a.end_beat, _session_end_beat(ctx) + 64)
    state = {}
    rounds, all_actions = [], []
    prev = None
    stopped = "rounds used up"
    first_report = last_report = None
    for k in range(a.max_rounds + 1):
        if on_round:
            on_round({"event": "listening", "round": k})
        rep = do_listen(ctx, a.start_beat, a.end_beat, a.tracks, None, a.style, a.roles,
                        tag=f"automix_r{k}")
        first_report = first_report or rep
        last_report = rep
        rd = {"round": k, "score": rep["score"], "_report": rep, "numbers": rep["numbers"],
              "critique": rep["critique"], "files": rep["files"], "fixes": []}
        if on_round:
            on_round({"event": "listened", "round": k, "report": rep})
        if prev is not None and rep["score"] > prev["score"] + 0.5 and prev.get("actions"):
            # the last round made it worse: take it back
            ok = ctx.bridge.undo(prev["actions"][0])
            all_actions = [x for x in all_actions if x not in prev["actions"]]
            rd["reverted_previous"] = bool(ok)
            rounds.append(rd)
            last_report = prev["_report"]   # the session is back where that round left it
            stopped = f"round {k - 1}'s fixes measured worse ({prev['score']} → {rep['score']}); taken back"
            if on_round:
                on_round({"event": "reverted", "round": k - 1})
            break
        state["names"] = {**state.get("names", {}), **(rep.get("names") or {})}
        fixes = [f for f in rep["findings"] if f.get("fix")
                 and _fix_key(f["fix"]) not in state.setdefault("cannot", set())]
        if not fixes:
            rounds.append(rd)
            stopped = "targets met"
            break
        if k == a.max_rounds:
            rounds.append(rd)
            break
        acts, done = [], 0
        for f in fixes:
            if done >= a.fixes_per_round:
                break
            res = apply_fix(ctx, f["fix"], state, scope_end)
            if not res["calls"]:
                # Stem cannot make this move here (no limiter, pump maxed):
                # say so once and stop proposing it
                state["cannot"].add(_fix_key(f["fix"]))
            else:
                done += 1
            ids = [i for _, _, r in res["calls"] for i in _ids(r)]
            acts += ids
            rd["fixes"].append({"finding": f["message"], "did": res["note"], "ok": res["ok"],
                                "tools": [t for t, _, _ in res["calls"]],
                                **({"errors": res["errors"]} if res.get("errors") else {})})
            if on_round:
                on_round({"event": "fixed", "round": k, "finding": f, "result": res})
        rd["actions"] = acts
        all_actions += acts
        rounds.append(rd)
        prev = rd
        if not acts:
            stopped = "nothing left that Stem can fix"
            break
    tonal = source = None
    if a.reference and a.tonal_source:
        source, rep2 = source_tone(ctx, a, last_report, state, scope_end)
        all_actions += source.pop("_actions", [])
        if rep2 is not None:
            last_report = rep2
        if on_round:
            on_round({"event": "source_tone", "result": source})
    if a.reference and a.tonal_master:
        tonal = tonal_match(ctx, a, last_report["files"].get("mix"))
        all_actions += tonal.pop("_actions", [])
        if on_round:
            on_round({"event": "tonal", "result": tonal})
    before, after = first_report["numbers"], last_report["numbers"]
    out = {
        "range_beats": [a.start_beat, a.end_beat], "range_mmss": first_report["range_mmss"],
        "rounds": [{k: v for k, v in r.items() if k not in ("actions", "_report")} for r in rounds],
        "stopped": stopped,
        "before": before, "after": after,
        "score_before": first_report["score"], "score_after": last_report["score"],
        "critique_after": last_report["critique"],
        "files": {"before": first_report["files"].get("mix"), "after": last_report["files"].get("mix")},
    }
    if source is not None:
        out["source_tone"] = source
    if tonal is not None:
        out["tonal"] = tonal
    if all_actions:
        out["action_id"] = all_actions[0]
        out["action_ids"] = all_actions
        out["undo"] = {"available": True, "action_id": all_actions[0],
                       "note": "undo this action_id to take back every change auto_mix made"}
    else:
        out["noop"] = True
    return out


def _run_add_eq(args: dict, ctx) -> dict:
    """add_eq through the registry (it validates the dict into its args model)."""
    from stem.tools import registry
    return registry.execute("add_eq", args, ctx)


def _eq_cut(ctx, track, mv) -> tuple:
    """Put one source move on the track's EQ, adding to a cut already in the
    same section at about the same frequency. (result, gain set)"""
    band = {k: mv[k] for k in ("kind", "freq_hz", "bandwidth_oct") if k in mv}
    g = float(mv["gain_db"])
    r = _run_add_eq({"track_id": track, "bands": [dict(band, gain_db=g)]}, ctx)
    try:
        b0 = (r.get("bands") or [{}])[0]
        rep = b0.get("replaced") or {}
        sec = b0.get("section")
        f_old, g_old = rep.get(f"Frequency {sec}"), float(rep.get(f"Gain {sec}") or 0.0)
        if f_old and g_old < 0 and abs(math.log2(float(f_old) / mv["freq_hz"])) <= 0.6:
            # (2026-11-06) the role's cap is the part's whole cut in the region,
            # however many passes: v3's pass took a kick already at -6 dB
            # under 50 Hz as a fresh part, and a second pass would have
            # stacked it to -12 (its fundamental, the punch)
            floor = float(mv.get("cap_db", -18.0))
            g = max(-18.0, min(g_old, max(floor, g + g_old)))
            r = _run_add_eq({"track_id": track, "bands": [dict(band, gain_db=g)]}, ctx)
        elif isinstance(r, dict) and not r.get("error"):
            # (2026-11-07) say why no older cut was merged: v4's live pass twice
            # left a fresh -4.8 dB lead cut over a -9 dB one (the mock merges to
            # -9) and nothing on record said which condition failed
            r = {**r, "merge": {"section": sec, "old_freq_hz": f_old, "old_gain_db": g_old,
                                "merged": False}}
    except Exception as e:                    # recorded, not swallowed
        r = {**(r if isinstance(r, dict) else {}), "merge_error": f"{type(e).__name__}: {e}"}
    return r, round(g, 1)


def source_tone(ctx, a, rep, state, scope_end):
    """Fix the tone at the source: from the last listen's solo renders, cut
    the parts that carry a region's excess over the reference (track EQ),
    listen again, and put the levels back with the balance rules (which
    measure level below BODY_HZ, so they do not undo the tone).
    Returns (result, the new report or None)."""
    from stem.ears import reference as R
    try:
        target = R.load_target(a.reference)
        x, sr = A.load(rep["files"]["mix"])
    except Exception as e:
        return {"error": f"source tone skipped: {e}", "_actions": []}, None
    cutoff = target.get("cutoff_hz", R.REF_CUTOFF_HZ)
    # (2026-11-06) the stretch auto_mix balances can miss a part that plays
    # elsewhere: v3's keys play under the first half of drop 1 and not in
    # drop 2, where the pass ran, so they were never cut. More spans: their
    # solo renders are pooled by duration with the main one.
    spans = [(rep, x)]
    for i, (s0, s1) in enumerate(a.tonal_spans or []):
        r_i = do_listen(ctx, s0, s1, a.tracks, None, a.style, a.roles, tag=f"tone_span{i}")
        spans.append((r_i, A.load(r_i["files"]["mix"])[0]))
    xs = np.concatenate([xx for _, xx in spans], axis=0) if len(spans) > 1 else x
    p0 = R.profile(xs, sr, window=(0.0, xs.shape[0] / sr), cutoff=cutoff)
    d0 = R.distance(p0, target)
    roles = {}
    for r_i, _ in spans:
        roles.update({t: (a.roles or {}).get(t) or C.role_of(t) for t in r_i.get("tracks", {})})
    powers = R.pool_powers([({t: m["band_pow"] for t, m in r_i.get("tracks", {}).items()
                              if m.get("audible") and m.get("band_pow")}, xx.shape[0] / sr)
                            for r_i, xx in spans])
    moves = R.source_moves(powers, p0, target, roles, amount=a.tonal_amount)
    out = {"target": target.get("name", a.reference), "before": {k: d0[k] for k in ("tonal_db", "outside_db")},
           "regions_before": R.region_gaps(p0, target), "moves": [], "_actions": []}
    if len(spans) > 1:
        out["spans_beats"] = [r_i["range_beats"] for r_i, _ in spans]
    if not moves:
        out["note"] = "no region is more than 1.5 dB over the reference, or no part can take the cut"
        return out, None
    for mv in moves:
        r, g = _eq_cut(ctx, mv["track"], mv)
        ok = _ok(r)
        out["_actions"] += _ids(r)
        out["moves"].append({**{k: mv[k] for k in ("track", "region", "kind", "freq_hz", "share", "why")},
                             "gain_db": g, "ok": ok, **({} if ok else {"error": str(r.get("error"))[:200]}),
                             **{k: r[k] for k in ("merge", "merge_error") if isinstance(r, dict) and k in r}})
    rep2 = do_listen(ctx, a.start_beat, a.end_beat, a.tracks, None, a.style, a.roles, tag="source_tone")
    rebal = []
    # (2026-11-06) the parts that carry a region still over the reference are
    # not brought back up by the balance rules: in v4's first pass the hit
    # balance put the hats (63% of the extra 8-16 kHz) 12 dB up, and the air
    # went from +4.9 to +7.5 dB over the reference.
    carriers = R.region_carriers(powers, p0, target)
    held = []
    for f in rep2["findings"]:
        fx = f.get("fix") or {}
        if (f.get("kind") == "balance" and fx and float(fx.get("delta_db") or 0) > 0
                and fx.get("track") in carriers):
            held.append({"finding": f["message"], "why": carriers[fx["track"]]})
            continue
        if f.get("kind") == "balance" and f.get("fix"):
            res = apply_fix(ctx, f["fix"], state, scope_end)
            out["_actions"] += [i for _, _, rr in res["calls"] for i in _ids(rr)]
            rebal.append({"finding": f["message"], "did": res["note"]})
    if rebal:
        rep2 = do_listen(ctx, a.start_beat, a.end_beat, a.tracks, None, a.style, a.roles, tag="source_tone_bal")
    x2, sr2 = A.load(rep2["files"]["mix"])
    if len(spans) > 1:                       # the other spans again, mix only
        d = render_dir(None)
        more = [A.load(ctx.bridge.render_audio(s0, s1, str(d), f"tone_span{i}_after")["file"])[0]
                for i, (s0, s1) in enumerate(a.tonal_spans or [])]
        x2 = np.concatenate([x2] + more, axis=0)
    p1 = R.profile(x2, sr2, window=(0.0, x2.shape[0] / sr2), cutoff=cutoff)
    d1 = R.distance(p1, target)
    if held:
        out["held"] = held
    out.update({"rebalance": rebal, "after": {k: d1[k] for k in ("tonal_db", "outside_db")},
                "regions_after": R.region_gaps(p1, target), "score_after": rep2["score"],
                "closer": d1["tonal_db"] < d0["tonal_db"]})
    return out, rep2


def _master_order(ctx):
    """(index of the ACE EQ, index of the limiter) on the master, None when absent."""
    eq = lim = None
    for p in ctx.bridge.get_plugins("Master").get("plugins") or []:
        if eq is None and (p.get("id") == EQ_ID or p.get("name") == "ACE EQ"):
            eq = p.get("index")
        if lim is None and any(n in (p.get("name") or "") for n in LIMITER_NAMES):
            lim = p.get("index")
    return eq, lim


def tonal_match(ctx, a, mix_file=None) -> dict:
    """Match the master's tonal balance to a reference target with the
    master's ACE EQ (it must sit before the limiter: build_hit puts a flat
    one there). Measure → EQ → render → measure; the EQ is taken back when
    the distance did not drop."""
    from stem.ears import reference as R
    try:
        target = R.load_target(a.reference)
    except (OSError, ValueError) as e:
        return {"error": f"no reference target {a.reference!r}: {e}", "_actions": []}
    d = render_dir(None)
    if not mix_file:
        mix_file = ctx.bridge.render_audio(a.start_beat, a.end_beat, str(d), "tonal_before")["file"]
    x, sr = A.load(mix_file)
    p0 = R.profile(x, sr, window=(0, x.shape[0] / sr))
    d0 = R.distance(p0, target)
    current = {}
    idx0 = _eq_on(ctx, "Master")
    if idx0 is not None:                      # what the EQ already does, so a pass refines it
        prm = _params(ctx, "Master", idx0)
        for kind, f, _r in R.TONAL_EQ:
            s = eq_section_for(prm, EqBand(kind={"lowshelf": "low_shelf", "highshelf": "high_shelf"}.get(kind, "bell"),
                                           freq_hz=f, gain_db=0))
            on = (prm.get(f"Filter {s}") or 0) >= 0.5
            near = s in "LH" or abs(math.log2(f / (prm.get(f"Frequency {s}") or f))) <= 1 / 3
            if on and near and prm.get(f"Gain {s}") is not None:
                current[f] = float(prm[f"Gain {s}"])
    moves = R.tonal_eq(p0, target, amount=a.tonal_amount, current=current)
    out = {"target": target.get("name", a.reference), "target_n": target.get("n"),
           "before": {k: d0[k] for k in ("tonal_db", "outside_db", "lufs_gap", "crest_gap")},
           "bands_before": d0["bands"], "moves": moves, "_actions": []}
    if not moves:
        out["note"] = "already within 1 dB of the reference in every EQ region"
        return out
    eq, lim = _master_order(ctx)
    if eq is not None and lim is not None and eq > lim:
        out["note"] = "the master's EQ sits after the limiter; tonal match skipped (it would raise peaks)"
        return out
    kinds = {"lowshelf": "low_shelf", "highshelf": "high_shelf", "bell": "bell"}
    bands = [EqBand(kind=kinds[m["kind"]], freq_hz=m["freq"], gain_db=m["gain_db"], bandwidth_oct=1.3)
             for m in moves]
    r = add_eq(AddEqArgs(track_id="Master", bands=bands), ctx)
    acts = _ids(r)
    if r.get("error"):
        out["error"] = r["error"]
        out["_actions"] = acts
        return out
    eq2, lim2 = _master_order(ctx)
    if lim2 is not None and eq2 is not None and eq2 > lim2:
        ctx.bridge.undo(acts[0])
        out["note"] = "no EQ before the limiter: the new one went after it, taken back"
        return out
    x2, sr2 = A.load(ctx.bridge.render_audio(a.start_beat, a.end_beat, str(d), "tonal_after")["file"])
    p1 = R.profile(x2, sr2, window=(0, x2.shape[0] / sr2))
    d1 = R.distance(p1, target)
    out["after"] = {k: d1[k] for k in ("tonal_db", "outside_db", "lufs_gap", "crest_gap")}
    out["bands_after"] = d1["bands"]
    if d1["tonal_db"] >= d0["tonal_db"]:
        if acts:
            ctx.bridge.undo(acts[0])
        out["kept"] = False
        out["note"] = "the EQ did not bring the mix closer to the reference; taken back"
        return out
    out["kept"] = True
    out["_actions"] = acts
    return out


@registry.register(
    "auto_mix",
    "Mix by ear, in a loop: listen to a stretch (the mix and each main part "
    "alone, rendered by Ardour), find what a mix engineer would — parts out "
    "of balance, one part masking another, a bass with no sidechain or "
    "fighting the kick, wide lows, harshness, true-peak overs — fix the worst "
    "few with Stem's own tools (gain/gain curve, add_eq bells, "
    "add_sidechain_pump, mono lows, the master ceiling), then listen again; "
    "stops when the targets are met, a round measures worse (taken back) or "
    "max_rounds is reached. Returns every round's critique, fixes and "
    "numbers, before vs after. ONE undo takes back everything (action_id).",
    AutoMixArgs)
def auto_mix(args, ctx):
    try:
        return do_auto_mix(ctx, args)
    except NotImplementedError as e:
        return {"error": str(e)}
    except Exception as e:
        return {"error": f"auto_mix failed: {e}"}
