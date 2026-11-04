"""From an idea in your head to a track: the arrangement track_from_idea
builds around a hummed hook (stem/tools/hum.py).

One style so far, afro_house (the Keinemusic-style playbook of
examples/afro_house_track.py, 2026-11-03): the hum becomes the log-drum
hook and the melody the chant sings; a beatbox, when given, becomes a
"Beatbox" drum track on the Afro House Kit that opens the track and rides
under the groove. Everything is made with Stem tool calls through
registry.execute, so every step is validated, verified and undoable.
"""
from __future__ import annotations

import math
from typing import Callable, Optional

FLATS = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
STYLES = ("afro_house",)

# sections in beats (4/4): 76 bars, about 2:31 at 121 bpm
INTRO, GROOVE, HOOK, BREAK, BUILD, PEAK, OUTRO, END = 0, 32, 96, 160, 192, 208, 272, 304
SECTIONS = [("Intro", INTRO), ("Groove", GROOVE), ("Hook", HOOK), ("Breakdown", BREAK),
            ("Build", BUILD), ("Peak", PEAK), ("Outro", OUTRO)]
PERC = ["conga_hi", "conga_lo", "conga_mute", "bongo_hi", "bongo_lo",
        "tom_hi", "tom_mid", "tom_lo", "tom_floor", "agogo_hi", "agogo_lo"]
TOPS = ["shaker", "hat", "rim", "clap"]
BEATBOX_KIT = {"kick": 36, "snare": 39, "hat": 42}      # Afro House Kit: kick, clap, closed hat
# sung percussion on the Afro House Kit: "cha" = the shaker, "pon" = the djembe bass
GROOVE_KIT = {"cha": 82, "pon": 64}


def groove_hook(groove: list, motif: list) -> list:
    """The pons of a sung groove as log-drum notes (one motif pitch per pon)."""
    pons = [g for g in groove if g["part"] == "pon"]
    out = []
    for i, (g, p) in enumerate(zip(pons, motif)):
        nxt = pons[i + 1]["beat"] if i + 1 < len(pons) else g["beat"] + 1
        out.append({"beat": g["beat"], "length": max(0.25, min(0.75, nxt - g["beat"])),
                    "pitch": int(p), "velocity": int(g.get("velocity", 100))})
    return out


def progression(tonic_pc: int, scale: str) -> str:
    """The afro house loop in the hum's key: i9 | i9 | VImaj7 | VII6 in
    minor (the 2026-11-03 track's Fm9 | Fm9 | Dbmaj7 | Eb6), Imaj9 | vi9 |
    IVmaj7 | V6 in major."""
    n = lambda k: FLATS[(tonic_pc + k) % 12]
    if scale == "minor":
        return f"{n(0)}m9 | {n(0)}m9 | {n(8)}maj7 | {n(10)}6"
    return f"{n(0)}maj9 | {n(9)}m9 | {n(5)}maj7 | {n(7)}6"


def phrase_beats(notes) -> float:
    end = max(n["beat"] + n["length"] for n in notes)
    return max(4.0, math.ceil((end - 1e-6) / 4.0) * 4.0)


def place(notes, centre: float, lo: int, hi: int) -> list:
    """Transpose by octaves so the median pitch sits nearest `centre`, then
    fold any stray note into lo..hi."""
    ps = sorted(n["pitch"] for n in notes)
    med = ps[len(ps) // 2]
    shift = 12 * round((centre - med) / 12)
    out = []
    for n in notes:
        p = n["pitch"] + shift
        while p < lo:
            p += 12
        while p > hi:
            p -= 12
        out.append({**n, "pitch": p})
    return out


def loop(notes, start: float, until: float, period: float, vel: int = 0, length=None) -> list:
    out, k = [], 0
    while start + k * period < until - 1e-6:
        for n in notes:
            b = start + k * period + n["beat"]
            if b >= until - 1e-6:
                continue
            ln = length if length is not None else n["length"]
            out.append({"pitch": int(n["pitch"]), "start_beat": round(b, 4),
                        "length_beats": round(min(ln, until - b), 4),
                        "velocity": int(max(1, min(127, n.get("velocity", 96) + vel)))})
        k += 1
    return out


def build_afro_house(execute: Callable, hook: list, tonic_pc: int, scale: str,
                     drums: Optional[list] = None, bpm: float = 121.0,
                     log: Optional[list] = None, groove: Optional[list] = None,
                     memo_clip: Optional[dict] = None) -> dict:
    """Make the track. execute(tool, **kw) -> result dict. hook: notes
    [{beat, length, pitch, velocity}] from the hum (beat 0 = its first
    note); drums: [{beat, part}] from a beatbox."""
    calls, errors = [], []
    first_action = []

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

    prog = progression(tonic_pc, scale)
    g = S("get_style_guide", style="afro house")
    I = (g or {}).get("instruments") or {}
    missing = [k for k in ("drums", "bass", "mallet", "pad", "riser") if not I.get(k)]
    if missing:
        return {"error": "the afro house playbook is missing installed instruments for: "
                         + ", ".join(missing), "calls": len(calls)}
    S("set_tempo", bpm=bpm)
    tracks = [("Kick", "drums"), ("Perc", "drums"), ("Tops", "drums"), ("Bass", "bass"),
              ("Hook", "mallet"), ("Pad", "pad"), ("Riser", "riser")]
    if drums or groove:
        tracks.insert(3, ("Beatbox", "drums"))
    for name, role in tracks:
        S("create_midi_track", name=name, instrument_id=I[role]["instrument_id"], preset=I[role]["preset"])

    # drums: the afro house playbook, sections remapped
    S("insert_drum_pattern", track_id="Kick", style="afro_house", parts=["kick"], bars=40, start_beat=INTRO, seed=1)
    S("insert_drum_pattern", track_id="Kick", style="afro_house", parts=["kick"], bars=16, start_beat=PEAK, seed=2)
    S("insert_drum_pattern", track_id="Tops", style="afro_house_minimal", parts=["shaker", "rim"], bars=4, start_beat=INTRO, seed=3)
    S("insert_drum_pattern", track_id="Tops", style="afro_house_minimal", bars=4, start_beat=16, seed=4)
    S("insert_drum_pattern", track_id="Tops", style="afro_house", parts=TOPS, bars=32, start_beat=GROOVE, seed=5)
    S("insert_drum_pattern", track_id="Tops", style="afro_house_break", parts=["shaker"], bars=8, start_beat=BREAK, seed=6, velocity_scale=0.85)
    S("insert_drum_pattern", track_id="Tops", style="afro_house", parts=["shaker", "rim", "hat"], bars=4, start_beat=BUILD, seed=8)
    S("insert_drum_pattern", track_id="Tops", style="afro_house_tribal", parts=TOPS, bars=16, start_beat=PEAK, seed=9)
    S("insert_drum_pattern", track_id="Tops", style="afro_house_minimal", bars=8, start_beat=OUTRO, seed=10)
    S("insert_drum_pattern", track_id="Perc", style="afro_house", parts=PERC, bars=4, start_beat=16, seed=11, velocity_scale=0.8)
    S("insert_drum_pattern", track_id="Perc", style="afro_house", parts=PERC, bars=16, start_beat=GROOVE, seed=12)
    S("insert_drum_pattern", track_id="Perc", style="afro_house_tribal", parts=PERC, bars=16, start_beat=HOOK, seed=13)
    S("insert_drum_pattern", track_id="Perc", style="afro_house_break", parts=PERC, bars=2, start_beat=BUILD, seed=14, velocity_scale=0.8)
    S("insert_drum_pattern", track_id="Perc", style="afro_house", parts=PERC, bars=2, start_beat=BUILD + 8, seed=15, velocity_scale=0.9)
    S("insert_drum_pattern", track_id="Perc", style="afro_house_tribal", parts=PERC, bars=16, start_beat=PEAK, seed=16)
    S("humanize", track_id="Perc", timing_beats=0.01, velocity=6, seed=17)

    # the beatbox: your groove opens the track, then rides under it
    if drums:
        bb = [{"beat": d["beat"], "length": 0.25, "pitch": BEATBOX_KIT[d["part"]],
               "velocity": d.get("velocity", 100)} for d in drums]
        period = phrase_beats(bb)
        notes = (loop(bb, INTRO, GROOVE, period) + loop(bb, GROOVE, BREAK, period, vel=-12)
                 + loop(bb, PEAK, OUTRO, period, vel=-12))
        S("insert_midi_notes", track_id="Beatbox", notes=notes)

    # a sung groove ("cha cha pon"): the shaker plays the chas, the djembe
    # bass the pons; it takes over from the voice memo after the intro
    if groove:
        gb = [{"beat": d["beat"], "length": 0.25, "pitch": GROOVE_KIT[d["part"]],
               "velocity": int(max(60, min(127, d.get("velocity", 100) + (6 if d["part"] == "pon" else 0))))}
              for d in groove]
        period_g = phrase_beats(gb)
        notes = (loop(gb, 16, GROOVE, period_g, vel=-6) + loop(gb, GROOVE, BREAK, period_g)
                 + loop([n for n in gb if n["pitch"] == GROOVE_KIT["cha"]], BREAK, BUILD, period_g, vel=-14)
                 + loop(gb, BUILD + 8, PEAK, period_g, vel=-4) + loop(gb, PEAK, OUTRO, period_g)
                 + loop(gb, OUTRO, OUTRO + 16, period_g, vel=-10))
        S("insert_midi_notes", track_id="Beatbox", notes=notes)

    # bass and pad: the loop in the hum's key
    S("insert_bassline", track_id="Bass", chords=prog, style="afro_roll", octave=1, repeat_to_bars=32, start_beat=GROOVE)
    S("insert_bassline", track_id="Bass", chords=prog, style="afro_roll", octave=1, repeat_to_bars=16, start_beat=PEAK)
    S("insert_chords", track_id="Pad", chords=prog, rhythm="sustain", repeat_to_bars=60, start_beat=GROOVE,
      velocity=80, low=53, high=77)

    # the hook: your hum, on the log drum
    hk = place(hook, 57, 48, 72) if groove else place(hook, 67, 58, 82)
    period = phrase_beats(hk)
    hn = (loop(hk, 16, GROOVE, period, vel=-16, length=0.3) + loop(hk, GROOVE, BREAK, period, length=0.3)
          + loop(hk, BUILD + 8, PEAK, period, vel=-10, length=0.3) + loop(hk, PEAK, OUTRO, period, length=0.3))
    S("insert_midi_notes", track_id="Hook", notes=hn)
    S("humanize", track_id="Hook", timing_beats=0.006, velocity=5, seed=18)

    # the chant sings your melody (a sung groove: your own syllables, in order)
    chant_words = " ".join(d["part"] for d in groove) if groove else None
    if groove:
        # the chant sings your groove back: every syllable you sang, in order,
        # the pons on the log-drum motif and the chas a fifth up
        motif = iter(n["pitch"] for n in sorted(hook, key=lambda n: n["beat"]))
        line = []
        for d in groove:
            p = next(motif, tonic_pc + 48) if d["part"] == "pon" else 48 + (tonic_pc + 7) % 12
            line.append({"beat": d["beat"], "length": 0.25, "pitch": p})
        ch = place(line, 56, 48, 64)
    else:
        ch = place(hook, 56, 48, 64)
    chant = [{"beat": n["start_beat"], "beats": n["length_beats"], "pitch": n["pitch"]}
             for n in loop(ch, HOOK, BREAK, period)]
    chant_peak = [{"beat": n["start_beat"], "beats": n["length_beats"], "pitch": n["pitch"]}
                  for n in loop(ch, PEAK, OUTRO, period)]
    chant_break = [{"beat": n["start_beat"], "beats": min(n["length_beats"] * 1.6, 4.0), "pitch": n["pitch"]}
                   for n in loop(ch, BREAK, BUILD, period)]
    words = "o-e ya ma o-e ya o"
    if groove and chant_words:
        words = chant_words
    S("render_vocal_chop", text=words, notes=chant, voice="male", layers=4,
      gate=0.9, scoop=1.0, fall=-1.5, name="Chant")
    S("render_vocal_chop", text=words, notes=chant_break, voice="male", layers=4,
      gate=0.95, scoop=1.0, fall=-1.0, name="Chant Break")
    S("render_vocal_chop", text=words, notes=chant_peak, voice="male", layers=4,
      gate=0.9, scoop=1.0, fall=-1.5, name="Chant Peak")

    # the memo itself: your voice opens the track, locked to the grid, and
    # comes back under the breakdown as a texture
    memo_tracks = []
    if memo_clip:
        r = S("import_audio_clip", **{**memo_clip, "beat": 0, "name": "Memo", "target_lufs": memo_clip.get("target_lufs", -17)})
        memo_tracks.append((r or {}).get("track_id") or "Memo")
        r = S("import_audio_clip", **{**memo_clip, "beat": BREAK + 16, "name": "Memo Echo",
                                      "target_lufs": memo_clip.get("target_lufs", -17) - 8})
        memo_tracks.append((r or {}).get("track_id") or "Memo Echo")

    S("add_riser", track_id="Riser", start_beat=BUILD, end_beat=PEAK, from_db=-30, noise_db=-10)

    # shared space
    S("create_bus", name="Reverb")
    S("add_effect", track_id="Reverb", effect_id="urn:dragonfly:room")
    for p_, v_ in {"Dry Level": 0, "Decay": 2.5, "Low Cut": 150}.items():
        S("set_plugin_parameter", track_id="Reverb", plugin="Dragonfly Room Reverb", parameter=p_, value=v_)
    S("create_bus", name="Delay")
    S("add_effect", track_id="Delay", effect_id="urn:ardour:a-delay")
    for p_, v_ in {"Sync BPM": 1, "Divisor": 3, "Dotted": 1, "Dry/Wet": 100, "Feedback": 45, "LPF": 4000}.items():
        S("set_plugin_parameter", track_id="Delay", plugin="ACE Delay", parameter=p_, value=v_)
    S("add_send", tracks=["Chant", "Chant Break", "Chant Peak"], bus_id="Reverb", level_db=-8)
    S("add_send", tracks=["Hook", "Pad"], bus_id="Reverb", level_db=-10)
    S("add_send", tracks=["Perc"], bus_id="Reverb", level_db=-18)
    S("add_send", tracks=["Chant", "Chant Peak", "Hook"], bus_id="Delay", level_db=-14)
    S("add_send", tracks=["Chant Break"], bus_id="Delay", level_db=-12)
    if memo_tracks:
        S("add_send", tracks=memo_tracks, bus_id="Reverb", level_db=-12)
        S("add_send", tracks=memo_tracks[1:], bus_id="Delay", level_db=-10)

    # the music bus: hook and pad, filtered as one
    S("create_bus", name="Music", tracks=["Hook", "Pad"])
    S("route_to_bus", tracks=["Reverb", "Delay"], bus_id="Music")
    S("add_filter_sweep", track_id="Music", kind="lowpass", resonance=1.6, sweeps=[
        {"start_beat": 16, "end_beat": GROOVE, "from_hz": 500, "to_hz": 18000, "curve": "ease_in"},
        {"start_beat": BREAK, "end_beat": BREAK + 16, "from_hz": 18000, "to_hz": 1500},
        {"start_beat": BREAK + 16, "end_beat": BUILD, "from_hz": 1500, "to_hz": 900},
        {"start_beat": BUILD, "end_beat": PEAK, "from_hz": 900, "to_hz": 18000, "curve": "ease_in"},
        {"start_beat": OUTRO, "end_beat": END, "from_hz": 18000, "to_hz": 800}])
    S("add_filter_sweep", track_id="Pad", kind="lowpass", resonance=1.2, sweeps=[
        {"start_beat": GROOVE, "end_beat": BREAK, "from_hz": 500, "to_hz": 2500},
        {"start_beat": BREAK, "end_beat": BUILD, "from_hz": 2500, "to_hz": 7000},
        {"start_beat": BUILD, "end_beat": PEAK, "from_hz": 7000, "to_hz": 2500},
        {"start_beat": PEAK, "end_beat": OUTRO, "from_hz": 2500, "to_hz": 4500}])
    S("write_automation", track_id="Pad", parameter="gain", points=[
        {"beat": GROOVE, "value": -16}, {"beat": BREAK - 4, "value": -16}, {"beat": BREAK + 8, "value": -10},
        {"beat": BUILD, "value": -10}, {"beat": PEAK, "value": -14}])

    # the pump and a mono sub
    for a, b in ((GROOVE, BREAK), (PEAK, OUTRO)):
        S("add_sidechain_pump", track_id="Bass", kick_track_id="Kick", start_beat=a, end_beat=b, depth_db=5, release_beats=0.5)
        S("add_sidechain_pump", track_id="Music", kick_track_id="Kick", start_beat=a, end_beat=b, depth_db=3, release_beats=0.6)
    S("set_plugin_parameter", track_id="Bass", plugin="Stereo Balance Control", parameter="Channel Assignment", value=4)
    pan = [{"beat": PEAK + k * 16, "value": (-0.3 if k % 2 == 0 else 0.3)} for k in range(5)]
    S("write_automation", track_id="Perc", parameter="pan", points=pan)
    S("add_compressor", track_id="Perc", character="punch")

    # balance (the afro house mix's measured balance)
    gains = {"Kick": 2, "Perc": -8, "Tops": -8.5, "Bass": 1, "Hook": 1,
             "Chant": -7.5, "Chant Break": -5, "Chant Peak": -7.5}
    if drums:
        gains["Beatbox"] = -6
    if groove:
        gains["Beatbox"] = -3
    for t, db in gains.items():
        S("set_track_gain", track_id=t, gain_db=db)
    S("add_master_chain", drive_db=3.0)
    S("write_automation", track_id="Master", parameter="gain", points=[
        {"beat": END - 16, "value": 0}, {"beat": END, "value": -14}, {"beat": END + 4, "value": -90}])
    for name, beat in SECTIONS:
        S("add_marker", name=name, beat=beat)
    spb = 60.0 / bpm

    def mmss(b):
        s = b * spb
        return f"{int(s // 60)}:{int(s % 60):02d}"
    return {"progression": prog, "bpm": bpm, "calls": len(calls), "errors": errors,
            "first_action_id": first_action[0] if first_action else None,
            "hook_period_beats": period, "hook_notes": len(hn), "chant_notes": len(chant) + len(chant_peak) + len(chant_break),
            "beatbox_notes": len(notes) if (drums or groove) else 0,
            "memo_tracks": memo_tracks,
            "sections": [{"name": n, "beat": b, "time": mmss(b)} for n, b in SECTIONS] +
                        [{"name": "End", "beat": END, "time": mmss(END)}],
            "end_beat": END}
