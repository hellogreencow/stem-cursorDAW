"""The dark drop (track_from_idea(structure="hit", mood="dark"), 2026-11-07).

Oli on the bright hit (v1-v4, 2026-11-07): "The drop sucks it sounds like
Mario kart music". What made it sound like a kart game: a bright pluck
playing a busy stepwise six-note melody on top of the drop, heroic
major-sounding chords (i-VI-III-VII), a bouncy offbeat bass and clean, dry
synths. A deep / afro-tech house drop in his world (Keinemusic, Diplo's
house side) is carried by the kick and the bass; the hook is sparse; the
chords are dark minor 9ths held for bars; the sounds are filtered,
saturated and pumping. This builds that song shape:

- A minor (any minor key), ~123 bpm; chords i9 | i9 | iv9 | iv9 (two bars
  each), the breakdown i11 | bVImaj7 | iv9 | v7; voiced low (C3-G4) and
  low-passed at 2-4 kHz on a Music bus that pumps under the kick.
- The drop is the KICK and a rolling, saturated BASS: Surge "Evilous"
  (picked by a live audition for weight with motion and little top) with a low-pass that opens and closes every two bars,
  root-heavy, five notes a bar, off the kick, plus a sub layer for weight.
- Drums: at most three parts at once (kick, clap on 2 and 4, sparse
  offbeat hats in the drops); a snare roll only in the builds.
- The hook: the memo's syllables (his voice) sung on a three-note minor
  motif, call and answer with a variation, an octave under the old lead;
  one dark stab under it. No pluck lead; nothing above ~3 kHz plays a melody.
- Tension: a 32-beat filtered build with a riser and a snare roll, one beat
  of silence, the drop at beat 80 (0:39 at 123 bpm); drop 2 adds a layer
  (the bass an octave up, distorted, and a second chop answer), not a
  brighter melody.
"""
from __future__ import annotations

from typing import Callable, Optional

from .ideas import (FLATS, MINOR, H_INTRO, H_VERSE, H_BUILD, H_DROP, H_BREAK, H_BUILD2, H_DROP2,
                    H_OUTRO, H_END, HIT_SECTIONS, HIT_LIMITER, hook_rhythm, loop)

MOODS = ("bright", "dark")
DARK_KEY = (9, "minor")                 # A minor
DARK_BPM = 123.0
DARK_KIT = "Stem Deep Dark Kit"
#: Surge XT roles (stem/surge.py) for the dark drop
DARK_SURGE_ROLES = {"bass": "dark_bass", "grit": "dark_bass", "sub": "sub", "stab": "dark_stab", "pad": "dark_pad"}
#: (2026-11-07) the role a dark track prefers over its role's first pick,
#: from the live audition (LIVE_ARDOUR.md, "Dark drop")
DARK_PREFER = {"bass": "Basses/Evilous", "grit": "Basses/Dist Bass 1", "sub": "Basses/Sub 1", "stab": "Keys/Soft Suitcase",
               "pad": "Pads/Moody Statement"}
#: the motif the chops sing: scale degrees (0 = the tonic), three notes,
#: call / answer / call variation / answer variation (one per two bars)
DARK_MOTIF = [[0, 2, 0], [0, 2, -3], [0, 2, 3], [2, 0, -2]]
DARK_PHRASE_BARS = 2
#: starting faders (dB); auto_mix finishes them
#: (2026-11-07 audition RMS on one phrase: Evilous -7.5, Dist Bass 1 -10.4, Sub 1 -12.0,
#: Soft Suitcase -10.4, Moody Statement -11.3 dB)
DARK_GAINS = {"Drums": 0, "Hats": -17, "Sub": -15, "Bass": -9, "Bass Grit": -13, "Chords": -8,
              "Pad": -14, "Vocal Chops": -4, "Chop Answer": -9}
#: (2026-11-07, live) Surge's "Sub 1" and "Evilous" sound an octave under
#: the MIDI note: the first render's solo Sub peaked at 36.7 Hz (D1) for a
#: D2 note and the reese at 27 Hz, and the drop measured +11 dB over the
#: reference at 40 Hz with a crest of 8.3 dB. The bass parts are written an
#: octave up so they sound at A1 (55 Hz) / D2 (73 Hz).
DARK_BASS_OCTAVE = 1
#: (2026-11-07, live) the sub's note length: 1.35 beats (to the next kick)
#: left the second render's drops at crest 9.1 dB; shorter notes leave the
#: kick room between them
DARK_SUB_BEATS = 0.8
DARK_BASS_BEATS = 0.42
#: the limiter's drive: held back before the drops (verse >= 3 LU under them).
#: drop2_offset (2026-11-08, live): at the same drive drop 2 (the grit layer on
#: top) measured 0.44 LU louder than drop 1, at ~0.5 LU per dB of drive
DARK_DRIVE = {"pre": 1.0, "build": 3.5, "drop": 7.5, "break": 2.0, "drop2_offset": -0.8}
#: (2026-11-08) a soft clipper before the master's compressor and limiter
#: (add_master_chain clip_db); None = off. Live at -10 LUFS on drop 1, 3 dB
#: under the mix's peak: crest 9.00 -> 9.19 dB alone, and 9.44 -> 9.21 on top
#: of the punch moves below (it took back what they gained), 6 dB under: no
#: gain. Kept as an option, off.
DARK_CLIP_DB = None
#: the Music bus low-pass (Hz): pads and stabs never open past this in a drop
DARK_MUSIC_LP = 3200.0
#: tone at the source: no part carries melody above ~3 kHz
DARK_TONE_EQ = {
    # (2026-11-07, live) the first render's drop: the drums made the most 1-3 kHz
    # of any part (the kick's 1.1 kHz knock and the clap at 2.3 kHz)
    "Drums": [{"kind": "bell", "freq_hz": 2300, "gain_db": -4, "bandwidth_oct": 1.2}],
    "Hats": [{"kind": "high_shelf", "freq_hz": 9000, "gain_db": -8}],
    "Vocal Chops": [{"kind": "high_shelf", "freq_hz": 3000, "gain_db": -6},
                    {"kind": "bell", "freq_hz": 300, "gain_db": 2, "bandwidth_oct": 1.5}],
    "Chop Answer": [{"kind": "high_shelf", "freq_hz": 3000, "gain_db": -6}],
    "Bass": [{"kind": "high_shelf", "freq_hz": 2500, "gain_db": -9}],
    "Bass Grit": [{"kind": "high_shelf", "freq_hz": 2500, "gain_db": -6}],
}


def dark_progression(tonic_pc: int) -> tuple:
    """(drop / verse loop, breakdown loop) in a minor key: i9 i9 iv9 iv9,
    and i11 bVImaj7 iv9 v7."""
    n = lambda k: FLATS[(tonic_pc + k) % 12]
    return (f"{n(0)}m9 | {n(0)}m9 | {n(5)}m9 | {n(5)}m9",
            f"{n(0)}m11 | {n(8)}maj7 | {n(5)}m9 | {n(7)}m7")


def bass_root(tonic_pc: int, k: int) -> int:
    """MIDI note of a root in the bass register (A1..G#2, ~52-104 Hz)."""
    p = 33 + (tonic_pc + k - 9) % 12
    return p


def dark_bass(tonic_pc: int, start: float, until: float, octave: int = 0) -> list:
    """The rolling bass: root-heavy, off the kick (the kick owns every beat),
    five notes a bar; bar 2 of each chord lifts to the octave on the & of 4
    and the iv bars walk back down to the root."""
    out = []
    bar, b = 0, start
    # (2026-11-07, live) 0.3-beat notes (with the bass 2.5 LU under the kick)
    # measured crest 9.0 / 9.2 against 9.1 / 9.2 at 0.42 and drop 1 brighter
    # (1-6 kHz -16.2 vs -16.9 dB): not kept
    L = DARK_BASS_BEATS
    pat = [(0.5, L, 0, 112), (1.5, L, 0, 104), (2.25, 0.2, 0, 92), (2.5, L, 0, 108), (3.5, L, 0, 100)]
    pat2 = [(0.5, L, 0, 112), (1.5, L, 0, 104), (2.25, 0.2, 0, 92), (2.5, L, 0, 108), (3.5, 0.2, 12, 104),
            (3.75, 0.2, 0, 96)]
    while b < until - 1e-6:
        chord = (bar // 2) % 2                     # 0: i, 1: iv
        r = bass_root(tonic_pc, 0 if chord == 0 else 5) + 12 * octave
        for off, ln, iv, v in (pat if bar % 2 == 0 else pat2):
            if b + off < until - 1e-6:
                out.append({"pitch": r + iv, "start_beat": b + off, "length_beats": ln, "velocity": v})
        b += 4
        bar += 1
    return out


def dark_sub(tonic_pc: int, start: float, until: float, octave: int = 0) -> list:
    """The sub under the reese: the root on the & of 1 and 3, held to the
    next kick (weight without fighting the kick's transient)."""
    out, bar, b = [], 0, start
    while b < until - 1e-6:
        r = bass_root(tonic_pc, 0 if (bar // 2) % 2 == 0 else 5) + 12 * octave
        for off in (0.5, 2.5):
            if b + off < until - 1e-6:
                out.append({"pitch": r, "start_beat": b + off, "length_beats": DARK_SUB_BEATS, "velocity": 104})
        b += 4
        bar += 1
    return out


def dark_motif(rhythm: list, tonic_pc: int, octave: int = 4) -> list:
    """The chops' hook: per two bars, three notes on the first three onsets
    of your rhythm (a short call), DARK_MOTIF's four variations in turn;
    notes [{beat, length, pitch}] over 8 bars (32 beats)."""
    base = 12 * (octave + 1) + tonic_pc
    on = [b for b in rhythm if b < 4.0][:3]
    if len(on) < 3:
        on = [0.0, 0.75, 1.5]

    def pitch(d):
        return base + 12 * (d // 7) + MINOR[d % 7]
    out = []
    for k, degs in enumerate(DARK_MOTIF):
        for i, (b, d) in enumerate(zip(on, degs)):
            nxt = on[i + 1] if i + 1 < len(on) else 4.0 + 2.0
            out.append({"beat": 8.0 * k + b, "length": round(max(0.25, min(nxt - b - 0.05, 2.5)), 3),
                        "pitch": pitch(d), "velocity": 104 if i == 0 else 96})
    return out


def dark_drums(start: float, until: float, clap: bool = True, vel: int = 112) -> list:
    out = []
    for k in range(int(start), int(until)):
        out.append({"pitch": 36, "start_beat": float(k), "length_beats": 0.25, "velocity": vel})
        if clap and k % 2 == 1:
            out.append({"pitch": 39, "start_beat": float(k), "length_beats": 0.25, "velocity": vel - 8})
    return out


def snare_roll(start: float, until: float, pitch: int = 38) -> list:
    """A build's roll: 8ths, then 16ths, then 32nds over the last bar,
    velocity rising; stops one beat before `until` (the beat of silence)."""
    out, b = [], start
    span = until - 1 - start
    while b < until - 1 - 1e-6:
        x = (b - start) / span
        step = 0.5 if x < 0.5 else (0.25 if x < 0.875 else 0.125)
        out.append({"pitch": pitch, "start_beat": round(b, 4), "length_beats": step * 0.9,
                    "velocity": int(60 + 60 * x)})
        b += step
    return out


def dark_drive_points(D: dict) -> list:
    """The master limiter's drive over the dark drop (same sections as the hit);
    drop 2 at D["drop"] + D["drop2_offset"] (0 when absent)."""
    d2 = round(D["drop"] + float(D.get("drop2_offset", 0.0)), 2)
    return [{"beat": 0, "value": D["pre"]}, {"beat": H_BUILD, "value": D["pre"]},
            {"beat": H_DROP - 0.05, "value": D["build"]}, {"beat": H_DROP, "value": D["drop"]},
            {"beat": H_BREAK - 0.05, "value": D["drop"]}, {"beat": H_BREAK, "value": D["break"]},
            {"beat": H_DROP2 - 0.05, "value": D["build"]}, {"beat": H_DROP2, "value": d2},
            {"beat": H_OUTRO - 0.05, "value": d2}, {"beat": H_OUTRO, "value": D["build"]}]


#: (2026-11-08) the punch moves: a cleaner low end. The dark drops measured
#: crest 9.1 / 9.2 dB against a 9.5 target. With the limiter holding the peaks
#: at its ceiling, crest is the ceiling minus the drop's RMS, and at a given
#: loudness (LUFS, which K-weights the lows down) the RMS is set by how much
#: of the drop sits under ~90 Hz: 69% of drop 1's power was at 50-90 Hz, where
#: the kick (tuned A1), the sub AND the reese's fundamental all sat on 55 Hz,
#: and the 50 Hz third-octave was +4.8 dB over the house reference. So the
#: reese and its grit layer leave the sub's octave to the sub (low shelf
#: -10 dB at 100 Hz) and the sub comes down 4 dB. Live on drop 1 at -10 LUFS:
#: crest 9.00 -> 9.32 (reese shelf) -> 9.44 (sub -2.5) -> 9.51 (sub -4).
#: Applied after auto_mix (its balance would put a quieter sub back up).
DARK_PUNCH_EQ = {
    "Bass": [{"kind": "low_shelf", "freq_hz": 100, "gain_db": -10}],
    "Bass Grit": [{"kind": "low_shelf", "freq_hz": 100, "gain_db": -10}],
    "Sub": [{"kind": "bell", "freq_hz": 60, "gain_db": -4.0, "bandwidth_oct": 2.0}],
}


#: the sub's cut in DARK_PUNCH_EQ (dB): -4 measured the most punch (crest 9.51
#: on drop 1); -2.5 is the middle ground (9.44) that keeps more weight.
DARK_SUB_CUT_DB = -4.0


def punch_eq(sub_cut_db: Optional[float] = None) -> dict:
    """DARK_PUNCH_EQ with the sub's bell at `sub_cut_db` (None: the default
    -4). A cut only: 0 leaves the sub alone (no Sub band), a boost is refused."""
    if sub_cut_db is None:
        return {t: [dict(b) for b in bands] for t, bands in DARK_PUNCH_EQ.items()}
    sub_cut_db = float(sub_cut_db)
    if sub_cut_db > 0 or sub_cut_db < -24:
        raise ValueError(f"sub_cut_db must be a cut between -24 and 0 dB, got {sub_cut_db}")
    eq = {t: [dict(b) for b in bands] for t, bands in DARK_PUNCH_EQ.items()}
    if sub_cut_db == 0:
        eq.pop("Sub")
    else:
        for b in eq["Sub"]:
            b["gain_db"] = sub_cut_db
    return eq


def apply_punch(execute: Callable, tracks: Optional[list] = None,
                sub_cut_db: Optional[float] = None) -> dict:
    """The punch moves (DARK_PUNCH_EQ) on a built dark drop, through the
    tools: add_eq per part (reusing the part's ACE EQ). Call it after
    auto_mix. tracks: the parts that exist (default: all three).
    sub_cut_db: the sub's cut (default -4; -2.5 keeps more low end)."""
    done, errors = [], []
    for t, bands in punch_eq(sub_cut_db).items():
        if tracks is not None and t not in tracks:
            continue
        r = execute("add_eq", {"track_id": t, "bands": bands})
        if isinstance(r, dict) and r.get("error"):
            errors.append({"track_id": t, "error": r["error"]})
        else:
            done.append(t)
    out = {"punch": done, "errors": errors}
    if sub_cut_db is not None:
        out["sub_cut_db"] = float(sub_cut_db)
    return out


def gap_points(base: float, drops=(H_DROP, H_DROP2), beats: float = 1.0) -> list:
    """A gain lane at `base` with `beats` of silence before each drop."""
    pts = [{"beat": 0, "value": base}]
    for d in drops:
        pts += [{"beat": d - beats - 0.02, "value": base}, {"beat": d - beats, "value": -40},
                {"beat": d - 0.02, "value": -40}, {"beat": d, "value": base}]
    return pts


def bass_filter_sweeps(start: float, until: float, lo: float = 280.0, hi: float = 1400.0,
                       beats: float = 8.0) -> list:
    """The bass's filter movement: opens over two bars, closes over the next
    two (add_filter_sweep takes at most 32 sweeps per call: the whole song's
    bass at one bar each was 52, refused live on 2026-11-07)."""
    out, b, up = [], start, True
    while b < until - 1e-6:
        e = min(b + beats, until)
        out.append({"start_beat": b, "end_beat": e, "from_hz": lo if up else hi, "to_hz": hi if up else lo,
                    "curve": "ease_in" if up else "linear"})
        b, up = e, not up
    return out


def dark_instruments(S) -> Optional[dict]:
    """{role: {"instrument_id", "preset"}} from list_instruments: Surge XT
    for the bass, sub, stab and pad, the Deep Dark Kit (or the Punch House
    Kit) for drums; None when Surge XT's Stem presets are missing."""
    from stem import surge as SG
    from stem.kits import DRUMKV1_URI
    inst = (S("list_instruments") or {}).get("instruments") or []
    if not any(e.get("id") == SG.SURGE_URI for e in inst):
        return None
    out = {}
    for role, srole in DARK_SURGE_ROLES.items():
        p = SG.pick(srole, SG.installed_presets(S, srole), prefer=DARK_PREFER.get(role))
        if not p:
            return None
        out[role] = {"instrument_id": p[0], "preset": p[1]}
    kits = next((e for e in inst if e.get("id") == DRUMKV1_URI), None)
    names = (kits or {}).get("presets") or []
    for k in (DARK_KIT, "Stem Punch House Kit"):
        if k in names:
            out["kit"] = {"instrument_id": DRUMKV1_URI, "preset": k}
            break
    return out if out.get("kit") else None


def build_dark(execute: Callable, hook: Optional[list], tonic_pc: int, groove: Optional[list] = None,
               bpm: float = DARK_BPM, log: Optional[list] = None, memo_clip: Optional[dict] = None,
               memo_path: Optional[str] = None) -> dict:
    """The dark drop. execute(tool, **kw) -> result dict; groove: a sung
    groove's hits [{beat, part}] (its pons give the hook's rhythm); hook: a
    hum's notes (rhythm only). Always minor."""
    calls, errors, first_action = [], [], []

    def S(tool, **kw):
        r = execute(tool, **kw)
        calls.append(tool)
        if isinstance(r, dict) and r.get("error"):
            errors.append((tool, r["error"]))
        elif isinstance(r, dict) and r.get("action_id") and not first_action:
            first_action.append(r["action_id"])
        if log is not None:
            log.append({"tool": tool, "args": kw, "ok": not (isinstance(r, dict) and r.get("error"))})
        return r

    drop_prog, break_prog = dark_progression(tonic_pc)
    I = dark_instruments(S)
    if I is None:
        return {"error": "the dark drop needs Surge XT with Stem's presets (python -m stem.surge install) "
                         "and Stem's drum kits (python -m stem.kits install), then restart Ardour",
                "calls": len(calls)}
    afro = (S("get_style_guide", style="afro house") or {}).get("instruments") or {}
    riser = afro.get("riser")
    if not riser:
        return {"error": "the dark drop needs a riser instrument (the afro house playbook's)", "calls": len(calls)}
    S("set_tempo", bpm=bpm)
    tracks = [("Drums", I["kit"]), ("Hats", I["kit"]), ("Sub", I["sub"]), ("Bass", I["bass"]),
              ("Bass Grit", I["grit"]), ("Chords", I["stab"]), ("Pad", I["pad"]), ("Riser", riser)]
    for name, ins in tracks:
        S("create_midi_track", name=name, instrument_id=ins["instrument_id"], preset=ins["preset"])

    # drums: kick alone in the verse's first half, the clap joins; a snare
    # roll in the builds; one beat of silence before each drop
    drums = (dark_drums(H_VERSE, H_VERSE + 16, clap=False, vel=100) + dark_drums(H_VERSE + 16, H_BUILD, vel=102)
             + dark_drums(H_BUILD, H_BUILD + 16, vel=106) + dark_drums(H_BUILD + 16, H_DROP - 4, clap=False, vel=106)
             + dark_drums(H_DROP, H_BREAK) + dark_drums(H_BUILD2 + 8, H_BUILD2 + 24, clap=False, vel=104)
             + dark_drums(H_DROP2, H_OUTRO) + dark_drums(H_OUTRO, H_OUTRO + 24, vel=100)
             + snare_roll(H_BUILD + 16, H_DROP) + snare_roll(H_BUILD2 + 16, H_DROP2))
    S("insert_midi_notes", track_id="Drums", notes=drums)
    hats = [{"pitch": 42, "start_beat": b + 0.5, "length_beats": 0.25, "velocity": 84 if b % 2 else 72}
            for a, z in ((H_DROP, H_BREAK), (H_DROP2, H_OUTRO)) for b in range(a, z)]
    hats += [{"pitch": 46, "start_beat": b + 3.5, "length_beats": 0.25, "velocity": 70}
             for b in range(H_DROP2, H_OUTRO, 8)]
    S("insert_midi_notes", track_id="Hats", notes=hats)

    # bass: the sub from the verse on, the reese rolls in the drops and builds
    o = DARK_BASS_OCTAVE
    sub = (dark_sub(tonic_pc, H_VERSE, H_BUILD, o) + dark_sub(tonic_pc, H_DROP, H_BREAK, o)
           + dark_sub(tonic_pc, H_DROP2, H_OUTRO + 16, o))
    S("insert_midi_notes", track_id="Sub", notes=sub)
    bass = (dark_bass(tonic_pc, H_VERSE + 16, H_BUILD + 28, o) + dark_bass(tonic_pc, H_DROP, H_BREAK, o)
            + dark_bass(tonic_pc, H_BUILD2 + 16, H_DROP2 - 4, o) + dark_bass(tonic_pc, H_DROP2, H_OUTRO, o)
            + dark_bass(tonic_pc, H_OUTRO, H_OUTRO + 16, o))
    S("insert_midi_notes", track_id="Bass", notes=bass)
    # drop 2's added layer: the bass an octave up, distorted, filtered
    S("insert_midi_notes", track_id="Bass Grit", notes=dark_bass(tonic_pc, H_DROP2, H_OUTRO, octave=o + 1))

    # chords: dark minor 9ths, voiced low, two bars each
    ck = dict(low=48, high=67)
    S("insert_chords", track_id="Pad", chords=drop_prog, rhythm="sustain", repeat_to_bars=12, start_beat=H_INTRO,
      velocity=80, **ck)
    S("insert_chords", track_id="Chords", chords=drop_prog, rhythm="deep", repeat_to_bars=8, start_beat=H_VERSE + 16,
      velocity=84, **ck)
    S("insert_chords", track_id="Chords", chords=drop_prog, rhythm="deep", repeat_to_bars=16, start_beat=H_DROP,
      velocity=90, gate=0.6, **ck)
    S("insert_chords", track_id="Pad", chords=break_prog, rhythm="sustain", repeat_to_bars=8, start_beat=H_BREAK,
      velocity=84, **ck)
    S("insert_chords", track_id="Pad", chords=drop_prog, rhythm="sustain", repeat_to_bars=8, start_beat=H_BUILD2,
      velocity=80, **ck)
    S("insert_chords", track_id="Chords", chords=drop_prog, rhythm="deep", repeat_to_bars=16, start_beat=H_DROP2,
      velocity=92, gate=0.6, **ck)
    S("insert_chords", track_id="Pad", chords=drop_prog, rhythm="sustain", repeat_to_bars=8, start_beat=H_OUTRO,
      velocity=76, **ck)

    # the hook: his syllables on a three-note minor call
    rhythm = hook_rhythm(groove, hook)
    motif = dark_motif(rhythm, tonic_pc)
    sung = lambda a, z, stretch=1.0: [{"beat": n["start_beat"], "pitch": n["pitch"],
                                       "beats": round(min(n["length_beats"] * stretch, 3.0), 3)}
                                      for n in loop(motif, a, z, 32)]
    vocals = []
    if memo_path:
        ch = sung(H_BUILD + 16, H_DROP - 1) + sung(H_DROP, H_BREAK) + sung(H_BREAK + 16, H_BUILD2, 1.5) + \
            sung(H_DROP2, H_OUTRO)
        r = S("render_memo_chops", memo_path=memo_path, notes=ch, name="Vocal Chops", target_lufs=-17)
        if isinstance(r, dict) and not r.get("error"):
            vocals.append(r.get("track_id") or "Vocal Chops")
        # drop 2's second chop: the answer an octave down, a beat late
        ans = [{**n, "beat": n["beat"] + 1.0, "pitch": n["pitch"] - 12} for n in sung(H_DROP2, H_OUTRO - 1)]
        r = S("render_memo_chops", memo_path=memo_path, notes=ans, name="Chop Answer", target_lufs=-19)
        if isinstance(r, dict) and not r.get("error"):
            vocals.append(r.get("track_id") or "Chop Answer")

    memo_tracks = []
    if memo_clip:
        r = S("import_audio_clip", **{**memo_clip, "beat": 0, "name": "Memo", "target_lufs": memo_clip.get("target_lufs", -16)})
        memo_tracks.append((r or {}).get("track_id") or "Memo")
        r = S("import_audio_clip", **{**memo_clip, "beat": H_BREAK + 8, "name": "Memo Echo",
                                      "target_lufs": memo_clip.get("target_lufs", -16) - 7})
        memo_tracks.append((r or {}).get("track_id") or "Memo Echo")

    S("add_riser", track_id="Riser", start_beat=H_BUILD + 8, end_beat=H_DROP - 1, from_db=-30, noise_db=-12)
    S("add_riser", track_id="Riser", start_beat=H_BUILD2 + 8, end_beat=H_DROP2 - 1, from_db=-30, noise_db=-10)

    # space: a dark room and a dotted-8th delay on the chops
    S("create_bus", name="Reverb")
    S("add_effect", track_id="Reverb", effect_id="urn:dragonfly:room")
    for p_, v_ in {"Dry Level": 0, "Decay": 2.8, "Low Cut": 200, "High Cut": 6000}.items():
        S("set_plugin_parameter", track_id="Reverb", plugin="Dragonfly Room Reverb", parameter=p_, value=v_)
    S("create_bus", name="Delay")
    S("add_effect", track_id="Delay", effect_id="urn:ardour:a-delay")
    for p_, v_ in {"Sync BPM": 1, "Divisor": 3, "Dotted": 1, "Dry/Wet": 100, "Feedback": 40, "LPF": 2500}.items():
        S("set_plugin_parameter", track_id="Delay", plugin="ACE Delay", parameter=p_, value=v_)
    if vocals:
        S("add_send", tracks=vocals, bus_id="Reverb", level_db=-8)
        S("add_send", tracks=vocals, bus_id="Delay", level_db=-12)
    S("add_send", tracks=["Chords", "Pad"] + memo_tracks, bus_id="Reverb", level_db=-10)

    # weight and grit: the reese saturated and its filter moving
    S("add_drive", track_id="Bass", amount="warm")       # gritty measured crest 9.1 (2026-11-07)
    S("add_drive", track_id="Bass Grit", amount="heavy", distort=True)
    S("add_filter_sweep", track_id="Bass", kind="lowpass", resonance=2.0, sweeps=(
        bass_filter_sweeps(H_VERSE + 16, H_BUILD, 220, 600) + bass_filter_sweeps(H_BUILD, H_DROP, 300, 900)
        + bass_filter_sweeps(H_DROP, H_BREAK) + bass_filter_sweeps(H_BUILD2 + 16, H_DROP2, 300, 900)
        + bass_filter_sweeps(H_DROP2, H_OUTRO + 16)))
    S("add_filter_sweep", track_id="Bass Grit", kind="lowpass", resonance=1.5, sweeps=
      bass_filter_sweeps(H_DROP2, H_OUTRO, 500, 1800))
    S("add_drive", track_id="Chords", amount="warm")

    # the music bus: chords filtered dark, opening (only to DARK_MUSIC_LP) through the builds
    S("create_bus", name="Music", tracks=["Chords", "Pad"])
    S("add_filter_sweep", track_id="Music", kind="lowpass", resonance=1.2, sweeps=[
        {"start_beat": H_INTRO, "end_beat": H_VERSE, "from_hz": 400, "to_hz": 900},
        {"start_beat": H_VERSE, "end_beat": H_BUILD, "from_hz": 900, "to_hz": 1800},
        {"start_beat": H_BUILD, "end_beat": H_DROP - 1, "from_hz": 600, "to_hz": DARK_MUSIC_LP, "curve": "ease_in"},
        {"start_beat": H_BREAK, "end_beat": H_BREAK + 4, "from_hz": DARK_MUSIC_LP, "to_hz": 1500},
        {"start_beat": H_BUILD2, "end_beat": H_DROP2 - 1, "from_hz": 600, "to_hz": DARK_MUSIC_LP, "curve": "ease_in"},
        {"start_beat": H_OUTRO + 8, "end_beat": H_END, "from_hz": DARK_MUSIC_LP, "to_hz": 500}])

    gains = dict(DARK_GAINS)
    gains = {t: g for t, g in gains.items() if t not in ("Vocal Chops", "Chop Answer") or t in vocals}
    for t in ["Music", "Bass", "Sub", "Bass Grit", "Hats"] + vocals:
        base = gains.pop(t, 0)
        S("write_automation", track_id=t, parameter="gain", points=gap_points(base))

    # the pump: everything but the kick ducks under it
    for a, b in ((H_VERSE, H_BREAK), (H_BUILD2, H_END)):
        S("add_sidechain_pump", track_id="Bass", kick_track_id="Drums", start_beat=a, end_beat=b, depth_db=7, release_beats=0.4)
        S("add_sidechain_pump", track_id="Sub", kick_track_id="Drums", start_beat=a, end_beat=b, depth_db=9, release_beats=0.45)
    for a, b in ((H_DROP, H_BREAK), (H_DROP2, H_OUTRO)):
        S("add_sidechain_pump", track_id="Music", kick_track_id="Drums", start_beat=a, end_beat=b, depth_db=5, release_beats=0.55)
    S("add_sidechain_pump", track_id="Bass Grit", kick_track_id="Drums", start_beat=H_DROP2, end_beat=H_OUTRO,
      depth_db=7, release_beats=0.4)
    for t, bands in DARK_TONE_EQ.items():
        if not t.startswith(("Vocal", "Chop")) or t in vocals:
            S("add_eq", track_id=t, bands=bands)
    S("add_compressor", track_id="Drums", character="punch")
    for t, db in gains.items():
        S("set_track_gain", track_id=t, gain_db=db)
    mc = {"drive_db": DARK_DRIVE["pre"]}
    if DARK_CLIP_DB is not None:
        mc["clip_db"] = DARK_CLIP_DB
    S("add_master_chain", **mc)
    S("write_automation", track_id="Master", parameter="plugin", plugin=HIT_LIMITER,
      plugin_parameter="Input Gain", points=dark_drive_points(DARK_DRIVE))
    S("write_automation", track_id="Master", parameter="gain", points=[
        {"beat": H_END - 12, "value": 0}, {"beat": H_END, "value": -14}, {"beat": H_END + 4, "value": -90}])
    for name, beat in HIT_SECTIONS:
        S("add_marker", name=name, beat=beat)
    spb = 60.0 / bpm

    def mmss(b):
        s = b * spb
        return f"{int(s // 60)}:{s % 60:04.1f}"
    nm = lambda p: FLATS[p % 12] + str(p // 12 - 1)
    return {"structure": "hit", "mood": "dark", "progression": drop_prog, "breakdown_progression": break_prog,
            "bpm": bpm, "calls": len(calls), "errors": errors,
            "first_action_id": first_action[0] if first_action else None,
            "hook_rhythm_beats": rhythm[:3], "hook": [nm(n["pitch"]) for n in motif],
            "bass_bar": [nm(n["pitch"]) + "@" + str(n["start_beat"]) for n in dark_bass(tonic_pc, 0, 8)],
            "bass_notes": len(bass), "sub_notes": len(sub), "sound": "surge", "vocal": "chops" if vocals else "none",
            "vocal_tracks": vocals, "instruments": {k: (v or {}).get("preset") for k, v in I.items()},
            "memo_tracks": memo_tracks, "drive": dict(DARK_DRIVE),
            "sections": [{"name": n, "beat": b, "time": mmss(b)} for n, b in HIT_SECTIONS] +
                        [{"name": "End", "beat": H_END, "time": mmss(H_END)}],
            "end_beat": H_END}
