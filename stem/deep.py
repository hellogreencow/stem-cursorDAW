"""The warm palette (track_from_idea(structure="hit", mood="deep"), 2026-11-09).

Oli on the dark song (2026-11-09): "It's shit. Weird instruments that don't
flow. The steel drums is not the way to go". What read as a steel drum,
measured on the dark song's solo renders (LIVE_ARDOUR.md, "Warm palette"):
the "Vocal Chops" -- his beatbox syllables struck through a tuned
Karplus-Strong comb (stem/ears/chops.py) at A4-D5, the steel pan's tenor
register: an attack, a ring that falls 20 dB in ~0.5 s, and partials at the
octave and the twelfth that are often louder than the note itself (the
tuning of a pan's note). Under them the stabs (Soft Suitcase, a struck
Rhodes, gated to 0.6) and a five-notes-a-bar staccato bass: three plucked,
decaying parts and no sustained one carrying the drop.

This build keeps the hit's sections and calibration and changes the palette:
fewer parts, all sustained and in one key (A minor by default):

- Drums: kick and clap (the Deep Dark Kit), a 16th shaker and offbeat hats;
  a snare roll only in the builds.
- Bass: ONE round, sub-heavy Surge patch (warm_bass, picked by a live
  audition for a harmonic tone that holds while the key is down), legato:
  long notes that overlap the next by a hair, a passing tone into each
  chord change.
- Chord bed: ONE sustained pad (warm_pad), the chords voice-led so two
  voices are held across every change (G3 and E4 throughout the loop:
  Am9 G3 B3 C4 E4 -> Fmaj9 G3 A3 C4 E4 -> Dm9 F3 A3 C4 E4 -> Em11 G3 A3 D4 E4),
  each chord held its two bars and tied into the next, low-passed, gently
  pumped.
- Hook: at most ONE smooth sustained line (warm_hook), slow notes tied
  into each other, in the drop's second half and all of drop 2; nothing
  above the pad's low-pass carries melody.
- The memo: never pitched. If used, only as itself, filtered and low (the
  intro and an echo in the breakdown).
"""
from __future__ import annotations

from typing import Callable, Optional

from .ideas import (FLATS, H_INTRO, H_VERSE, H_BUILD, H_DROP, H_BREAK, H_BUILD2, H_DROP2, H_OUTRO, H_END,
                    HIT_SECTIONS, HIT_LIMITER)
from . import dark

DEEP_BPM = 122.0
#: Surge XT roles (stem/surge.py) for the warm palette
DEEP_SURGE_ROLES = {"bass": "warm_bass", "pad": "warm_pad", "hook": "warm_hook"}
#: the live audition's picks (2026-11-09, LIVE_ARDOUR.md "Warm palette"):
#: Sub 3 holds (-0.1 dB after 3 beats), harmonic (0.001), a little body
#: (120-500 Hz -12 dB) and no top (1-6 kHz -41 dB); MKS-70 Warm Pad the
#: lowest centroid of the sustained pads (199 Hz), 1-6 kHz -27 dB, 0.6 s
#: attack, 1.3 s release; Sine Lead harmonic, 0.19 s attack, holds, 1-6 kHz -60 dB
#: (2026-11-10) the hook is Owl, not Sine Lead: Sine Lead's held E4 has
#: harmonics 28 dB under its fundamental, a whistle (reads_as_whistle)
DEEP_PREFER = {"bass": "Basses/Sub 3", "pad": "Pads/MKS-70 Warm Pad", "hook": "Leads/Owl"}
#: patches that sound an octave under the written note: the hook is written
#: this many octaves up so it sounds at E4-C5 (Owl's written E4 measured
#: 164.8 Hz, E3, inside the pad's G3-E4)
DEEP_HOOK_OCTAVE = {"Owl": 1}
#: a sustained line above this fundamental (Hz) with its harmonics (H2..H8,
#: summed) under this many dB reads as a whistle: Sine Lead -28, Smoothness
#: World Cup -25; Owl -7
WHISTLE = {"f0_hz": 250.0, "harm_db": -20.0}


def reads_as_whistle(m: dict) -> bool:
    """m: {f0 (sounding Hz), harm_db (H2..H8 over H1)}: a near-pure sine up high."""
    if m.get("f0") is None or m.get("harm_db") is None:
        return False
    return m["f0"] > WHISTLE["f0_hz"] and m["harm_db"] < WHISTLE["harm_db"]


def hook_octave(preset: Optional[str]) -> int:
    """How many octaves the hook is written up for its patch (DEEP_HOOK_OCTAVE)."""
    name = (preset or "").split(": ")[-1]
    return DEEP_HOOK_OCTAVE.get(name, 0)
#: the patch must measure warm to be used (audition limits): a sound that
#: decays more than this while the key is held is struck (bell, mallet,
#: Rhodes tine, pluck), and inharmonic partials over this read metallic
WARM_LIMITS = {"sustain_db": -6.0, "inharm": 0.05, "centroid_hz": 1000.0}
#: the chord loop: (root offset from the tonic, name suffix, voicing as
#: offsets from the tonic's octave 3 [A3 = 0 for A minor]), two bars each.
#: Two voices (the tonic's b7 and 5th an octave up: G3 and E4 in A minor)
#: are held across every change; the rest move by step.
DEEP_LOOP = [(0, "m9", (-2, 2, 3, 7)),      # Am9   G3 B3 C4 E4
             (8, "maj9", (-2, 0, 3, 7)),    # Fmaj9 G3 A3 C4 E4
             (5, "m9", (-4, 0, 3, 7)),      # Dm9   F3 A3 C4 E4
             (7, "m11", (-2, 0, 5, 7))]     # Em11  G3 A3 D4 E4
def is_warm(m: dict) -> tuple:
    """(ok, why) for an audition measurement {sustain_db, inharm, centroid}:
    a patch that decays while the key is held (struck: bell, mallet, tine,
    pluck), rings inharmonic partials (metallic) or sits bright is refused."""
    if m.get("sustain_db") is not None and m["sustain_db"] < WARM_LIMITS["sustain_db"]:
        return False, f"decays {m['sustain_db']} dB while held (struck/plucked)"
    if m.get("inharm") is not None and m["inharm"] > WARM_LIMITS["inharm"]:
        return False, f"inharmonic partials ({m['inharm']})"
    if m.get("centroid") is not None and m["centroid"] > WARM_LIMITS["centroid_hz"]:
        return False, f"bright (centroid {m['centroid']} Hz)"
    return True, "warm"


DEEP_TIE = 0.25                 # beats each held note overlaps the next (legato)
#: the bass's written octave: Sub 3 sounds an octave under the note (the
#: audition's A2 measured 54.9 Hz), so A2 is written for A1
DEEP_BASS_BASE = 45             # A2 written
#: the roots of DEEP_LOOP in semitones from DEEP_BASS_BASE: A2 F2 D3 E3 (sounding A1 F1 D2 E2)
DEEP_BASS_ROOTS = (0, -4, 5, 7)
DEEP_GAINS = {"Drums": 0, "Shaker": -20, "Bass": -12, "Chords": -16, "Hook": -22}
#: the master limiter's drive (dB) per section (deep_drive_points). "intro"
#: holds over the intro, "break" over the whole breakdown (the dark curve ramps
#: break -> build across breakdown + build 2), "build2" starts build 2.
#: (2026-11-10) stem_flow measured intro -22.0, breakdown -22.5 LUFS against
#: drops at -10.3: 12 LU under, a dropout. The intro and breakdown now carry
#: the shaker and the bass, the pad opens wider, and memo_to_track's quiet
#: calibration (DEEP_QUIET_LUFS) sets these drives from a render of each.
DEEP_DRIVE = {"intro": 4.0, "pre": 2.0, "build": 3.5, "drop": 7.0, "break": 5.0, "build2": 2.0,
              "drop2_offset": -0.5}
#: (2026-11-10) the quiet sections' targets (LUFS), set by memo_to_track's
#: calibrate_quiet: (drive key, start beat, end beat, target). Drops sit at
#: ~-10: the intro ~6 LU under, the verse ~4.5, the breakdown ~5.5.
DEEP_QUIET_LUFS = [("intro", H_INTRO, H_VERSE, -16.0), ("pre", H_VERSE, H_BUILD, -14.5),
                   ("break", H_BREAK, H_BUILD2, -15.5)]
#: the Music bus low-pass (Hz) over the intro: was 500 -> 1000, a pad so
#: filtered it measured -22 LUFS; now it opens 900 -> 1400
DEEP_INTRO_LP = (900.0, 1400.0)
#: (2026-11-10) the warm palette's kit: the dark kick (A1, rings ~470 ms)
#: held an A under the F, D and E bars; the Deep Round Kit's kick is
#: centred on 52 Hz and rings ~205 ms (drumsynth.tonal_ring)
DEEP_KIT = "Stem Deep Round Kit"


def deep_drive_points(D: dict) -> list:
    """The limiter drive over the deep song: like dark.dark_drive_points, but
    the intro holds D["intro"] (default D["pre"]) and the breakdown holds
    D["break"] to its end; build 2 ramps from D["build2"] (default the old
    curve's start, D["break"]) to D["build"]."""
    pre = D["pre"]
    intro = D.get("intro", pre)
    d2 = round(D["drop"] + float(D.get("drop2_offset", 0.0)), 2)
    b2 = D.get("build2", D["break"])
    return [{"beat": 0, "value": intro}, {"beat": H_VERSE - 0.05, "value": intro},
            {"beat": H_VERSE, "value": pre}, {"beat": H_BUILD, "value": pre},
            {"beat": H_DROP - 0.05, "value": D["build"]}, {"beat": H_DROP, "value": D["drop"]},
            {"beat": H_BREAK - 0.05, "value": D["drop"]}, {"beat": H_BREAK, "value": D["break"]},
            {"beat": H_BUILD2 - 0.05, "value": D["break"]}, {"beat": H_BUILD2, "value": b2},
            {"beat": H_DROP2 - 0.05, "value": D["build"]}, {"beat": H_DROP2, "value": d2},
            {"beat": H_OUTRO - 0.05, "value": d2}, {"beat": H_OUTRO, "value": D["build"]}]
DEEP_MUSIC_LP = 2600.0
DEEP_TONE_EQ = {
    "Drums": [{"kind": "bell", "freq_hz": 2300, "gain_db": -4, "bandwidth_oct": 1.2}],
    "Shaker": [{"kind": "high_shelf", "freq_hz": 9000, "gain_db": -6}],
    # the pad's sub layer leaves the low end to the bass
    "Chords": [{"kind": "low_shelf", "freq_hz": 160, "gain_db": -12}],
    "Hook": [{"kind": "low_shelf", "freq_hz": 200, "gain_db": -8},
             {"kind": "high_shelf", "freq_hz": 2500, "gain_db": -6}],
}


def scale_pitch(tonic_pc: int, step: int, octave: int = 4) -> int:
    """MIDI pitch of a natural-minor scale step (0 = the tonic in `octave`,
    negative steps go down)."""
    minor = (0, 2, 3, 5, 7, 8, 10)
    o, d = divmod(step, 7)
    return 12 * (octave + 1 + o) + tonic_pc + minor[d]


def deep_progression(tonic_pc: int) -> str:
    n = lambda k: FLATS[(tonic_pc + k) % 12]
    return " | ".join(f"{n(r)}{q} | {n(r)}{q}" for r, q, _ in DEEP_LOOP)


def deep_voicings(tonic_pc: int) -> list:
    """[(root pc offset, [pitches])] of DEEP_LOOP in this key; the tonic's
    octave 3 is A3..G#4 wrapped so the voicing stays in ~F3..E4."""
    base = 57 + ((tonic_pc - 9 + 6) % 12) - 6          # the tonic in octave 3 nearest A3
    return [(r, [base + v for v in vs]) for r, _, vs in DEEP_LOOP]


def held_changes(voicings: list) -> list:
    """How many pitches each change keeps (the loop wraps)."""
    out = []
    for i, (_, v) in enumerate(voicings):
        nxt = voicings[(i + 1) % len(voicings)][1]
        out.append(len(set(v) & set(nxt)))
    return out


def deep_chords(tonic_pc: int, start: float, until: float, velocity: int = 84) -> list:
    """The chord bed: each voicing held its two bars; a pitch held into the
    next chord stays one note (no re-attack), the others overlap the next
    chord by DEEP_TIE beats."""
    vs = deep_voicings(tonic_pc)
    out, b, i = [], start, 0
    open_ = {}                                   # pitch -> its note (still sounding)
    while b < until - 1e-6:
        _, v = vs[i % len(vs)]
        end = min(b + 8.0, until)
        for p in list(open_):
            if p not in v:                       # leaves: tie a hair into the new chord
                n = open_.pop(p)
                n["length_beats"] = round(b + DEEP_TIE - n["start_beat"], 4)
        for p in v:
            if p not in open_:
                open_[p] = {"pitch": p, "start_beat": round(b, 4), "length_beats": 0.0, "velocity": velocity}
                out.append(open_[p])
        b, i = end, i + 1
    for n in open_.values():
        n["length_beats"] = round(until - n["start_beat"], 4)
    return out


def legato(notes: list, gap: float = 0.02) -> list:
    """Overlap is only for a CHANGE of pitch: a note that would still be
    sounding when the same pitch starts again is cut `gap` beats before it
    (MIDI's note-off of the first would otherwise end the second at once)."""
    out = sorted((dict(n) for n in notes), key=lambda n: n["start_beat"])
    for i, n in enumerate(out):
        for m in out[i + 1:]:
            if m["start_beat"] >= n["start_beat"] + n["length_beats"]:
                break
            if m["pitch"] == n["pitch"]:
                n["length_beats"] = round(max(0.05, m["start_beat"] - n["start_beat"] - gap), 4)
                break
    return out


def deep_bass(tonic_pc: int, start: float, until: float, loop_start: Optional[float] = None) -> list:
    """The bass: round and legato. Per chord (two bars): the root on the &
    of 1 held to the & of 2, again to the & of 3 and held over the bar
    line; bar 2 ends on a passing tone a whole step from the next root (G
    into F or A, C into D in A minor), none when the next root is a step
    away. Each note overlaps the next by a hair so a gliding patch slides.
    Roots (written; Sub 3 sounds an octave under): A2 F2 D3 E3.
    loop_start: the beat the chord loop under it started (default `start`),
    so a bass entering mid-loop plays the chord that is sounding."""
    base = DEEP_BASS_BASE + ((tonic_pc - 9 + 6) % 12) - 6
    roots = [base + o for o in DEEP_BASS_ROOTS]
    tie = round(DEEP_TIE * 0.4, 3)
    out, b, i = [], start, loop_index(start, loop_start)
    while b < until - 1e-6:
        r, nxt = roots[i % 4], roots[(i + 1) % 4]
        last = (nxt - 2 if nxt > r else nxt + 2) if abs(nxt - r) > 2 else r
        bar1 = [(0.5, 1.0, r), (1.5, 1.0, r), (2.5, 2.0, r)]
        bar2 = [(0.5, 1.0, r), (1.5, 1.0, r), (2.5, 1.0, r), (3.5, 1.0, last)]
        for k, bar in enumerate((bar1, bar2)):
            for off, ln, p in bar:
                s = b + 4 * k + off
                if s < until - 1e-6:
                    out.append({"pitch": p, "start_beat": round(s, 4),
                                "length_beats": round(min(ln + tie, until - s), 4), "velocity": 100})
        b, i = b + 8.0, i + 1
    return legato(out)


def loop_index(start: float, loop_start: Optional[float]) -> int:
    """Which chord of DEEP_LOOP (two bars each) sounds at `start` when the
    loop started at `loop_start` (None: it starts at `start`)."""
    if loop_start is None:
        return 0
    return int(round((start - loop_start) / 8.0)) % len(DEEP_LOOP)


def deep_hook(tonic_pc: int, start: float, until: float, loop_start: Optional[float] = None) -> list:
    """The one smooth line: over each chord a short pickup into a long held
    note (5.5 beats) that is a chord tone, tied into the next."""
    # stepwise, per chord: E4 G4 -> A4 (Am9's root), A4 B4 -> C5 (Fmaj9's
    # 5th), C5 B4 -> A4 (Dm9's 5th), B4 A4 -> G4 (Em11's 3rd), back to E4
    land = [0, 2, 0, -1]
    pick = [(-3, -1), (0, 1), (2, 1), (1, 0)]
    out, b, i = [], start, loop_index(start, loop_start)
    while b < until - 1e-6:
        p1, p2 = pick[i % 4]
        for off, ln, st in ((0.0, 1.5, p1), (1.5, 1.0, p2), (2.5, 5.75, land[i % 4])):
            s = b + off
            if s < until - 1e-6:
                out.append({"pitch": scale_pitch(tonic_pc, st, 4), "start_beat": round(s, 4),
                            "length_beats": round(min(ln + 0.1, until - s), 4), "velocity": 88})
        b, i = b + 8.0, i + 1
    return legato(out)


def deep_instruments(S) -> Optional[dict]:
    """{role: {"instrument_id", "preset"}}: Surge XT's warm roles and the
    Deep Dark Kit (or the Punch House Kit); None when missing."""
    from stem import surge as SG
    from stem.kits import DRUMKV1_URI
    inst = (S("list_instruments") or {}).get("instruments") or []
    if not any(e.get("id") == SG.SURGE_URI for e in inst):
        return None
    out = {}
    for role, srole in DEEP_SURGE_ROLES.items():
        p = SG.pick(srole, SG.installed_presets(S, srole), prefer=DEEP_PREFER.get(role))
        if not p:
            return None
        out[role] = {"instrument_id": p[0], "preset": p[1]}
    kits = next((e for e in inst if e.get("id") == DRUMKV1_URI), None)
    names = (kits or {}).get("presets") or []
    for k in (DEEP_KIT, dark.DARK_KIT, "Stem Punch House Kit"):
        if k in names:
            out["kit"] = {"instrument_id": DRUMKV1_URI, "preset": k}
            break
    return out if out.get("kit") else None


def shaker(start: float, until: float, vel: int = 70) -> list:
    """16th shaker (note 82), accents on the offbeat 8ths; offbeat closed hats."""
    out = []
    k = start
    while k < until - 1e-6:
        for j in range(4):
            out.append({"pitch": 82, "start_beat": round(k + 0.25 * j, 4), "length_beats": 0.2,
                        "velocity": vel + (14 if j == 2 else (0 if j % 2 else -10))})
        out.append({"pitch": 42, "start_beat": k + 0.5, "length_beats": 0.2, "velocity": vel + 4})
        k += 1
    return out


def build_deep(execute: Callable, tonic_pc: int, bpm: float = DEEP_BPM, log: Optional[list] = None,
               memo_clip: Optional[dict] = None, hook: bool = True) -> dict:
    """The warm deep house song. execute(tool, **kw) -> result dict. Always
    minor; the memo (memo_clip) only as itself, filtered and low."""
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

    I = deep_instruments(S)
    if I is None:
        return {"error": "the deep palette needs Surge XT with Stem's warm presets (python -m stem.surge "
                         "install) and Stem's drum kits (python -m stem.kits install), then restart Ardour",
                "calls": len(calls)}
    afro = (S("get_style_guide", style="afro house") or {}).get("instruments") or {}
    riser = afro.get("riser")
    S("set_tempo", bpm=bpm)
    tracks = [("Drums", I["kit"]), ("Shaker", I["kit"]), ("Bass", I["bass"]), ("Chords", I["pad"])]
    if hook:
        tracks.append(("Hook", I["hook"]))
    if riser:
        tracks.append(("Riser", riser))
    for name, ins in tracks:
        S("create_midi_track", name=name, instrument_id=ins["instrument_id"], preset=ins["preset"])

    dd = dark.dark_drums
    drums = (dd(H_VERSE, H_VERSE + 16, clap=False, vel=100) + dd(H_VERSE + 16, H_BUILD, vel=102)
             + dd(H_BUILD, H_BUILD + 16, vel=104) + dd(H_BUILD + 16, H_DROP - 4, clap=False, vel=104)
             + dd(H_DROP, H_BREAK) + dd(H_BUILD2 + 8, H_BUILD2 + 24, clap=False, vel=102)
             + dd(H_DROP2, H_OUTRO) + dd(H_OUTRO, H_OUTRO + 24, vel=100)
             + dark.snare_roll(H_BUILD + 16, H_DROP) + dark.snare_roll(H_BUILD2 + 16, H_DROP2))
    S("insert_midi_notes", track_id="Drums", notes=drums)
    # (2026-11-10) the shaker and the bass carry the intro and the breakdown
    # too (stem_flow: pad alone, -22 LUFS, a dropout before each drop)
    sh = (shaker(H_INTRO, H_VERSE + 16, 50) + shaker(H_VERSE + 16, H_BUILD + 16, 60) + shaker(H_DROP, H_BREAK)
          + shaker(H_BREAK + 8, H_BUILD2, 50) + shaker(H_BUILD2, H_BUILD2 + 16, 58)
          + shaker(H_DROP2, H_OUTRO) + shaker(H_OUTRO, H_OUTRO + 16, 62))
    S("insert_midi_notes", track_id="Shaker", notes=sh)

    # (2026-11-10) loop_start: stem_flow's build-2 bass started its loop on A
    # at beat 192 while the pad (looping since the breakdown, beat 144) was on
    # Dm9: two bars of A under Dm9, F under Em11; the breakdown hook likewise
    bass = (deep_bass(tonic_pc, H_INTRO + 8, H_BUILD + 28, loop_start=H_INTRO) + deep_bass(tonic_pc, H_DROP, H_BREAK)
            + deep_bass(tonic_pc, H_BREAK, H_BUILD2)
            + deep_bass(tonic_pc, H_BUILD2 + 16, H_DROP2 - 4, loop_start=H_BREAK)
            + deep_bass(tonic_pc, H_DROP2, H_OUTRO + 16))
    S("insert_midi_notes", track_id="Bass", notes=bass)
    chords = (deep_chords(tonic_pc, H_INTRO, H_DROP - 1, 76) + deep_chords(tonic_pc, H_DROP, H_BREAK, 84)
              + deep_chords(tonic_pc, H_BREAK, H_DROP2 - 1, 80) + deep_chords(tonic_pc, H_DROP2, H_END, 84))
    S("insert_midi_notes", track_id="Chords", notes=chords)
    hook_notes = []
    if hook:
        hook_notes = (deep_hook(tonic_pc, H_DROP + 32, H_BREAK) + deep_hook(tonic_pc, H_BREAK + 16, H_BUILD2, loop_start=H_BREAK)
                      + deep_hook(tonic_pc, H_DROP2, H_OUTRO))
        up = 12 * hook_octave((I.get("hook") or {}).get("preset"))
        hook_notes = [{**n, "pitch": n["pitch"] + up} for n in hook_notes]
        S("insert_midi_notes", track_id="Hook", notes=hook_notes)

    memo_tracks = []
    if memo_clip:
        r = S("import_audio_clip", **{**memo_clip, "beat": 0, "name": "Memo",
                                      "target_lufs": memo_clip.get("target_lufs", -22)})
        memo_tracks.append((r or {}).get("track_id") or "Memo")
        r = S("import_audio_clip", **{**memo_clip, "beat": H_BREAK + 8, "name": "Memo Echo",
                                      "target_lufs": memo_clip.get("target_lufs", -22) - 6})
        memo_tracks.append((r or {}).get("track_id") or "Memo Echo")
        for t in memo_tracks:          # a texture: no pitch, no top, no low end
            S("add_eq", track_id=t, bands=[{"kind": "low_shelf", "freq_hz": 250, "gain_db": -12},
                                           {"kind": "high_shelf", "freq_hz": 3000, "gain_db": -12}])
    if riser:
        S("add_riser", track_id="Riser", start_beat=H_BUILD + 8, end_beat=H_DROP - 1, from_db=-32, noise_db=-14)
        S("add_riser", track_id="Riser", start_beat=H_BUILD2 + 8, end_beat=H_DROP2 - 1, from_db=-32, noise_db=-12)

    S("create_bus", name="Reverb")
    S("add_effect", track_id="Reverb", effect_id="urn:dragonfly:room")
    for p_, v_ in {"Dry Level": 0, "Decay": 2.4, "Low Cut": 200, "High Cut": 5000}.items():
        S("set_plugin_parameter", track_id="Reverb", plugin="Dragonfly Room Reverb", parameter=p_, value=v_)
    # (2026-11-09, live) Dragonfly Room's Low Cut runs 0-200 Hz: 250 was refused
    S("add_send", tracks=["Chords"] + (["Hook"] if hook else []) + memo_tracks, bus_id="Reverb", level_db=-9)
    if hook:
        S("create_bus", name="Delay")
        S("add_effect", track_id="Delay", effect_id="urn:ardour:a-delay")
        for p_, v_ in {"Sync BPM": 1, "Divisor": 3, "Dotted": 1, "Dry/Wet": 100, "Feedback": 35, "LPF": 2000}.items():
            S("set_plugin_parameter", track_id="Delay", plugin="ACE Delay", parameter=p_, value=v_)
        S("add_send", tracks=["Hook"], bus_id="Delay", level_db=-14)

    music = ["Chords"] + (["Hook"] if hook else [])
    S("create_bus", name="Music", tracks=music)
    S("add_filter_sweep", track_id="Music", kind="lowpass", resonance=0.8, sweeps=[
        {"start_beat": H_INTRO, "end_beat": H_VERSE, "from_hz": DEEP_INTRO_LP[0], "to_hz": DEEP_INTRO_LP[1]},
        {"start_beat": H_VERSE, "end_beat": H_BUILD, "from_hz": DEEP_INTRO_LP[1], "to_hz": 1600},
        {"start_beat": H_BUILD, "end_beat": H_DROP - 1, "from_hz": 800, "to_hz": DEEP_MUSIC_LP, "curve": "ease_in"},
        {"start_beat": H_BREAK, "end_beat": H_BREAK + 8, "from_hz": DEEP_MUSIC_LP, "to_hz": 1800},
        {"start_beat": H_BUILD2, "end_beat": H_DROP2 - 1, "from_hz": 900, "to_hz": DEEP_MUSIC_LP, "curve": "ease_in"},
        {"start_beat": H_OUTRO + 8, "end_beat": H_END, "from_hz": DEEP_MUSIC_LP, "to_hz": 600}])

    gains = dict(DEEP_GAINS)
    if not hook:
        gains.pop("Hook")
    for t in ["Music", "Bass", "Shaker"]:
        S("write_automation", track_id=t, parameter="gain", points=dark.gap_points(gains.pop(t, 0)))
    for a, b in ((H_VERSE, H_BREAK), (H_BUILD2, H_END)):
        S("add_sidechain_pump", track_id="Bass", kick_track_id="Drums", start_beat=a, end_beat=b, depth_db=6,
          release_beats=0.5)
    for a, b in ((H_DROP, H_BREAK), (H_DROP2, H_OUTRO)):
        S("add_sidechain_pump", track_id="Music", kick_track_id="Drums", start_beat=a, end_beat=b, depth_db=3.5,
          release_beats=0.7)
    for t, bands in DEEP_TONE_EQ.items():
        if t != "Hook" or hook:
            S("add_eq", track_id=t, bands=bands)
    S("add_compressor", track_id="Drums", character="punch")
    for t, db in gains.items():
        S("set_track_gain", track_id=t, gain_db=db)
    S("add_master_chain", drive_db=DEEP_DRIVE["intro"])
    S("write_automation", track_id="Master", parameter="plugin", plugin=HIT_LIMITER,
      plugin_parameter="Input Gain", points=deep_drive_points(DEEP_DRIVE))
    S("write_automation", track_id="Master", parameter="gain", points=[
        {"beat": H_END - 12, "value": 0}, {"beat": H_END, "value": -14}, {"beat": H_END + 4, "value": -90}])
    for name, beat in HIT_SECTIONS:
        S("add_marker", name=name, beat=beat)
    spb = 60.0 / bpm
    mmss = lambda b: f"{int(b * spb // 60)}:{b * spb % 60:04.1f}"
    nm = lambda p: FLATS[p % 12] + str(p // 12 - 1)
    vs = deep_voicings(tonic_pc)
    return {"structure": "hit", "mood": "deep", "progression": deep_progression(tonic_pc), "bpm": bpm,
            "calls": len(calls), "errors": errors, "first_action_id": first_action[0] if first_action else None,
            "voicings": [[nm(p) for p in v] for _, v in vs], "held_per_change": held_changes(vs),
            "hook": [nm(n["pitch"]) for n in deep_hook(tonic_pc, 0, 32)],
            "hook_written_octave_up": hook_octave((I.get("hook") or {}).get("preset")) if hook else 0,
            "bass_line": [nm(n["pitch"]) for n in deep_bass(tonic_pc, 0, 32)],
            "bass_notes": len(bass), "chord_notes": len(chords), "hook_notes": len(hook_notes),
            "sound": "surge", "vocal": "none", "vocal_tracks": [],
            "instruments": {k: (v or {}).get("preset") for k, v in I.items()}, "memo_tracks": memo_tracks,
            "drive": dict(DEEP_DRIVE), "parts": [n for n, _ in tracks if n != "Riser"],
            "sections": [{"name": n, "beat": b, "time": mmss(b)} for n, b in HIT_SECTIONS] +
                        [{"name": "End", "beat": H_END, "time": mmss(H_END)}],
            "end_beat": H_END}
