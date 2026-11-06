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


# ---------------------------------------------------------------- the hit
# structure="hit" (2026-11-04, after Oli: "we need a strong hit, the one
# before was kinda like a group of people with drums"). The groove-first
# afro house track is percussion and a chant; a hit is a song: the groove
# underneath with at most three drum parts at once (a four-on-the-floor kick
# and clap, your groove, offbeat hats in the drops), a lead hook you can hum
# in call and answer whose rhythm is your pons, real chords (i-VI-III-VII)
# on keys, stabs and a pad, a melodic bass locked to the kick and pumped,
# Stem's own voice singing a short phrase on the hook, and the pop-dance
# shape: intro (your memo), verse, build, a big drop at 0:40, break, a second
# build and a final drop with an extra layer, outro.

H_INTRO, H_VERSE, H_BUILD, H_DROP, H_BREAK, H_BUILD2, H_DROP2, H_OUTRO, H_END = \
    0, 16, 48, 80, 144, 176, 208, 272, 304
HIT_SECTIONS = [("Intro", H_INTRO), ("Verse", H_VERSE), ("Build", H_BUILD), ("Drop", H_DROP),
                ("Breakdown", H_BREAK), ("Build 2", H_BUILD2), ("Drop 2", H_DROP2), ("Outro", H_OUTRO)]
# the call climbs to the octave over i and VI, the answer comes home over
# III and VII: scale degrees (0 = the tonic, 7 = its octave)
CALL_DEGREES = [4, 4, 2, 4, 6, 7]
ANSWER_DEGREES = [6, 6, 4, 2, 3, 1]
HIT_PHRASE = "come a-live"          # Stem's own words, sung on the end of the call and the answer
# limiter drive (dB): held back before the drops so the drops land >= 3 LU over the verse
HIT_DRIVE = {"pre": 2.0, "build": 5.0, "drop": 12.0, "break": 3.5}
#: the Surge sound (2026-11-04) is calibrated so the drop measures about
#: -9.5 LUFS (the reference house drops average -9.9) with the limiter at -1.5
#: (2026-11-05) drop drive lowered for punch: 8.5 dB measured crest 10.7 dB at -10.7 LUFS on v3
HIT_DRIVE_SURGE = {"pre": 1.0, "build": 4.0, "drop": 8.9, "break": 2.5}   # v4 (2026-11-06): 8.5 -> 8.9, measured
#: the hit's instruments when sound="surge": Surge XT roles (stem/surge.py)
#: and Stem's synthesized drum kit (stem/drumsynth.py)
HIT_SURGE_ROLES = {"bass": "bass", "keys": "keys", "stabs": "stabs", "pad": "pad", "lead": "pluck_lead"}
HIT_SURGE_KIT = "Stem Punch House Kit"
#: (2026-11-05) the patch a hit role prefers over its role's first pick. v2's
#: lead (Nice Pluck 3, the brightest pluck) carried 71% of the drop's 1-3 kHz
#: and 40% of its 8-16 kHz, which ran 4-8 dB over the reference house drops;
#: Nice Pluck 1 has 9 dB less 2-6 kHz and 16 dB less air for the same notes
#: (surge audition, 2026-11-04). The balance puts its level back on top.
HIT_SURGE_PREFER = {"lead": "Plucks/Nice Pluck 1"}
#: starting faders for the Surge sound, from the role audition of
#: 2026-11-04 (each patch's RMS on the same phrase; Rubber Bass ~14 dB hotter
#: than the rest); auto_mix fine-tunes them by ear
HIT_GAINS_SURGE = {"Drums": 0, "Beatbox": -8, "Hats": -10, "Bass": -11, "Keys": -5, "Stabs": -10,
                   "Pad": -13, "Lead": 3, "Lead Hi": -6, "Vocal Chops": -2}
MINOR = [0, 2, 3, 5, 7, 8, 10]
MAJOR = [0, 2, 4, 5, 7, 9, 11]


HIT_LIMITER = "x42-dpl - Digital Peak Limiter Stereo"


#: tone EQs the Surge sound gets at the source (2026-11-04): against the
#: reference house drops the first Surge render was 8-10 dB too bright at
#: 2.5-4 kHz and 8-16 kHz; solo renders of drop 2 put the top on the groove's
#: shaker samples (Beatbox, 2 dB under the whole mix's 8-16 kHz), the pluck
#: lead and the chops (6-7 dB under the mix at 2.5-4 kHz)
HIT_TONE_EQ = {
    # (2026-11-05, v3) the settings auto_mix(reference="house_drop") arrived at
    # on drop 2 when it cut the tone at the source: each part's solo render said
    # who carried the extra 8-16 kHz (hats 63%, the groove's shaker 37%), the
    # extra 315-800 Hz (the lead 69%) and the extra 40-50 Hz (kick 60%, bass 40%)
    "Drums": [{"kind": "low_shelf", "freq_hz": 45, "gain_db": -6}],
    "Bass": [{"kind": "low_shelf", "freq_hz": 45, "gain_db": -1.7},
             {"kind": "bell", "freq_hz": 500, "gain_db": -6, "bandwidth_oct": 1.3}],
    "Beatbox": [{"kind": "high_shelf", "freq_hz": 8000, "gain_db": -7.4}],
    "Hats": [{"kind": "high_shelf", "freq_hz": 8000, "gain_db": -16}],
    "Lead": [{"kind": "bell", "freq_hz": 500, "gain_db": -9, "bandwidth_oct": 1.3},
             {"kind": "bell", "freq_hz": 1800, "gain_db": -6, "bandwidth_oct": 1.6},
             {"kind": "high_shelf", "freq_hz": 9000, "gain_db": -3}],
    "Lead Hi": [{"kind": "bell", "freq_hz": 500, "gain_db": -3, "bandwidth_oct": 1.3},
                {"kind": "bell", "freq_hz": 1800, "gain_db": -6, "bandwidth_oct": 1.6}],
    "Stabs": [{"kind": "bell", "freq_hz": 500, "gain_db": -6, "bandwidth_oct": 1.3}],
    # (2026-11-06, v4) the keys play under drop 1, not drop 2: auto_mix with
    # tonal_spans=[drop 1] found them carrying 25% of the extra 315-800 Hz
    "Keys": [{"kind": "bell", "freq_hz": 500, "gain_db": -6, "bandwidth_oct": 1.3}],
    "Pad": [{"kind": "bell", "freq_hz": 500, "gain_db": -6, "bandwidth_oct": 1.3}],
    "Vocal Chops": [{"kind": "bell", "freq_hz": 3000, "gain_db": -3, "bandwidth_oct": 1.5},
                    {"kind": "bell", "freq_hz": 500, "gain_db": -3, "bandwidth_oct": 1.3}],
}


def hit_drive_points(D: dict) -> list:
    """The master limiter's drive (Input Gain, dB) over the hit: held back
    before the drops, full in the drops, D = {"pre", "build", "drop", "break"}."""
    return [{"beat": 0, "value": D["pre"]}, {"beat": H_BUILD, "value": D["pre"]},
            {"beat": H_DROP - 0.05, "value": D["build"]}, {"beat": H_DROP, "value": D["drop"]},
            {"beat": H_BREAK - 0.05, "value": D["drop"]}, {"beat": H_BREAK, "value": D["break"]},
            {"beat": H_DROP2 - 0.05, "value": D["build"]}, {"beat": H_DROP2, "value": D["drop"]},
            {"beat": H_OUTRO - 0.05, "value": D["drop"]}, {"beat": H_OUTRO, "value": D["build"]}]


def drive_for_lufs(D: dict, measured_drop_lufs: float, target=-9.5, max_drop=16.0) -> dict:
    """D with the drop's drive moved by the gap to the target loudness (a
    limiter's output loudness moves ~0.6-0.8 dB per dB of drive once it is
    working, so the move is the gap / 0.7, capped at max_drop)."""
    gap = target - measured_drop_lufs
    out = dict(D)
    out["drop"] = round(min(max_drop, max(0.0, D["drop"] + gap / 0.7)), 2)
    return out


def surge_instruments(S) -> Optional[dict]:
    """{role: {"instrument_id", "preset"}} for the hit with Surge XT and the
    Punch House Kit, from list_instruments; None when Surge XT or Stem's
    presets for it are not installed."""
    from stem import surge as SG
    from stem.kits import DRUMKV1_URI
    inst = (S("list_instruments") or {}).get("instruments") or []
    sx = next((e for e in inst if e.get("id") == SG.SURGE_URI), None)
    if not sx:
        return None
    have = set(sx.get("presets") or [])
    out = {}
    for role, srole in HIT_SURGE_ROLES.items():
        p = SG.pick(srole, have, prefer=HIT_SURGE_PREFER.get(role))
        if not p:
            return None
        out[role] = {"instrument_id": p[0], "preset": p[1]}
    kit = next((e for e in inst if e.get("id") == DRUMKV1_URI and HIT_SURGE_KIT in (e.get("presets") or [])), None)
    if kit:
        out["kit"] = {"instrument_id": DRUMKV1_URI, "preset": HIT_SURGE_KIT}
    return out


def hit_progression(tonic_pc: int, scale: str) -> str:
    """i - VI - III - VII in minor (Fm7 | Dbmaj7 | Abmaj7 | Eb), I - vi - IV - V in major."""
    n = lambda k: FLATS[(tonic_pc + k) % 12]
    if scale == "minor":
        return f"{n(0)}m7 | {n(8)}maj7 | {n(3)}maj7 | {n(10)}"
    return f"{n(0)}maj7 | {n(9)}m7 | {n(5)}maj7 | {n(7)}"


def hook_rhythm(groove: Optional[list], hook: Optional[list] = None) -> list:
    """The hook's rhythm in beats within a two-bar call: the pons of the
    first bar of your groove (at most 5), then a long landing note on the
    next downbeat. From a hum: its first five onsets."""
    if groove:
        pons = sorted({round(g["beat"] % 32, 4) for g in groove if g["part"] == "pon"})
        first = [b for b in pons if b < 4.0][:5]
        if len(first) < 3:
            first = [b for b in pons][:5]
            if first:
                first = [b - first[0] for b in first]
                first = [b for b in first if b < 4.0]
    else:
        ons = sorted(n["beat"] - hook[0]["beat"] for n in (hook or []))
        first = [b for b in ons if b < 4.0][:5]
    if len(first) < 3:
        first = [0.0, 0.5, 1.5, 3.0, 3.5]
    return first + [4.0]


def hit_hook(rhythm: list, tonic_pc: int, scale: str, octave_c: int = 5):
    """Call (two bars) and answer (two bars) as notes [{beat, length, pitch}]
    on the scale degrees CALL_DEGREES / ANSWER_DEGREES."""
    steps = MINOR if scale == "minor" else MAJOR
    base = 12 * (octave_c + 1) + tonic_pc
    if base > 12 * (octave_c + 1) + 4:
        base -= 12                                  # keep the tonic near C5..E5's octave below

    def pitch(d):
        return base + 12 * (d // 7) + steps[d % 7]
    out = []
    n = len(rhythm)
    for half, degs in ((0.0, CALL_DEGREES), (8.0, ANSWER_DEGREES)):
        degs = degs[-n:] if n <= len(degs) else degs + [degs[-1]] * (n - len(degs))
        for i, (b, d) in enumerate(zip(rhythm, degs)):
            nxt = rhythm[i + 1] if i + 1 < n else 7.5
            out.append({"beat": half + b, "length": round(max(0.25, min(nxt - b - 0.05, 3.0)), 3),
                        "pitch": pitch(d), "velocity": 104 if i in (0, n - 1) else 96})
    return out


def hit_bass(tonic_pc: int, scale: str, start: float, until: float) -> list:
    """A melodic bass locked to a four-on-the-floor kick: the root on the
    offbeats (the kick owns the downbeats), the octave on the & of 3, and a
    16th walk-up into each chord change."""
    roots = [0, 8, 3, 10] if scale == "minor" else [0, 9, 5, 7]
    out = []
    bar = 0
    b = start
    while b < until - 1e-6:
        r = 36 + (tonic_pc + roots[bar % 4]) % 12
        if r > 44:
            r -= 12
        nxt = 36 + (tonic_pc + roots[(bar + 1) % 4]) % 12
        if nxt > 44:
            nxt -= 12
        hits = [(0.5, 0.4, r, 108), (1.5, 0.4, r, 100), (2.5, 0.4, r + 12, 104), (3.5, 0.2, r, 96),
                (3.75, 0.2, nxt - 1 if nxt - 1 != r else nxt + 2, 92)]
        for off, ln, p, v in hits:
            if b + off < until - 1e-6:
                out.append({"pitch": p, "start_beat": b + off, "length_beats": ln, "velocity": v})
        b += 4
        bar += 1
    return out


def build_hit(execute: Callable, hook: Optional[list], tonic_pc: int, scale: str,
              groove: Optional[list] = None, bpm: float = 121.0, log: Optional[list] = None,
              memo_clip: Optional[dict] = None, phrase: str = HIT_PHRASE, sound: str = "stock",
              vocal: str = "robot", memo_path: Optional[str] = None) -> dict:
    """The hit (structure="hit"). execute(tool, **kw) -> result dict. groove:
    a sung groove's hits [{beat, part: cha|pon}]; hook: a hum's notes (used
    only for its rhythm when there is no groove)."""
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

    prog = hit_progression(tonic_pc, scale)
    afro = (S("get_style_guide", style="afro house") or {}).get("instruments") or {}
    pop = (S("get_style_guide", style="diplo") or {})
    popI = pop.get("instruments") or {}
    house = (S("get_style_guide", style="deep house") or {}).get("instruments") or {}
    I = {"kit": house.get("drums") or afro.get("drums"), "groove_kit": afro.get("drums"),
         "bass": afro.get("bass"), "keys": house.get("keys") or afro.get("pad"),
         "stabs": popI.get("stabs") or afro.get("pad"), "pad": afro.get("pad"),
         "lead": popI.get("lead") or afro.get("mallet"), "riser": afro.get("riser") or popI.get("noise")}
    surge = None
    if sound in ("auto", "surge"):
        surge = surge_instruments(S)
        if surge is None and sound == "surge":
            return {"error": "Surge XT with Stem's presets is not installed (python -m stem.surge install, "
                             "then restart Ardour)", "calls": len(calls)}
    if surge:
        I.update(surge)
    missing = [k for k, v in I.items() if not v]
    if missing:
        return {"error": "the hit needs installed instruments for: " + ", ".join(missing), "calls": len(calls)}
    S("set_tempo", bpm=bpm)
    tracks = [("Drums", "kit"), ("Beatbox", "groove_kit"), ("Hats", "kit" if surge else "groove_kit"), ("Bass", "bass"),
              ("Keys", "keys"), ("Stabs", "stabs"), ("Pad", "pad"), ("Lead", "lead"),
              ("Lead Hi", "lead"), ("Riser", "riser")]
    for name, role in tracks:
        S("create_midi_track", name=name, instrument_id=I[role]["instrument_id"], preset=I[role]["preset"])
    lead_setup = (pop.get("sound_setup") or {}).get("lead")
    if isinstance(lead_setup, dict) and I["lead"] is popI.get("lead") and not surge:
        for t in ("Lead", "Lead Hi"):
            for p_, v_ in lead_setup.items():
                S("set_plugin_parameter", track_id=t, plugin=0, parameter=p_, value=v_)

    # drum part 1: four on the floor + clap on 2 and 4 (no clap in the verse's first half)
    def four(a, b, clap_from=None, vel=112):
        out = []
        for k in range(int(a), int(b)):
            out.append({"pitch": 36, "start_beat": float(k), "length_beats": 0.25, "velocity": vel})
            if clap_from is not None and k >= clap_from and k % 2 == 1:
                out.append({"pitch": 39, "start_beat": float(k), "length_beats": 0.25, "velocity": vel - 6})
        return out
    drums = (four(H_VERSE, H_BUILD, clap_from=H_VERSE + 16, vel=100) + four(H_BUILD, H_BUILD + 16, clap_from=H_BUILD, vel=106)
             + four(H_DROP, H_BREAK, clap_from=H_DROP) + four(H_BUILD2, H_BUILD2 + 16, vel=106)
             + four(H_DROP2, H_OUTRO, clap_from=H_DROP2) + four(H_OUTRO, H_OUTRO + 24, clap_from=H_OUTRO, vel=100))
    S("insert_midi_notes", track_id="Drums", notes=drums)
    S("insert_drum_pattern", track_id="Drums", style="house_build", bars=4, start_beat=H_BUILD + 16, seed=21)
    S("insert_drum_pattern", track_id="Drums", style="house_build", bars=4, start_beat=H_BUILD2 + 16, seed=22)

    # drum part 2: your groove (chas on the shaker, pons on the djembe bass)
    if groove:
        gb = [{"beat": d["beat"], "length": 0.25, "pitch": GROOVE_KIT[d["part"]],
               "velocity": int(max(60, min(127, d.get("velocity", 100))))} for d in groove]
        pg = phrase_beats(gb)
        notes = (loop(gb, 8, H_VERSE, pg, vel=-14) + loop(gb, H_VERSE, H_BUILD + 16, pg, vel=-4)
                 + loop(gb, H_DROP, H_BREAK, pg) + loop([n for n in gb if n["pitch"] == GROOVE_KIT["cha"]], H_BREAK + 16, H_BUILD2, pg, vel=-16)
                 + loop(gb, H_BUILD2, H_BUILD2 + 16, pg, vel=-6) + loop(gb, H_DROP2, H_OUTRO, pg)
                 + loop(gb, H_OUTRO, H_END - 8, pg, vel=-8))
        S("insert_midi_notes", track_id="Beatbox", notes=notes)
    # drum part 3: offbeat open hats, only in the drops
    hats = [{"pitch": 46, "start_beat": b + 0.5, "length_beats": 0.25, "velocity": 92}
            for a, z in ((H_DROP, H_BREAK), (H_DROP2, H_OUTRO)) for b in range(a, z)]
    S("insert_midi_notes", track_id="Hats", notes=hats)

    # chords: keys carry the verse and the break, stabs and the pad the drops
    S("insert_chords", track_id="Keys", chords=prog, rhythm="deep", repeat_to_bars=8, start_beat=H_INTRO,
      velocity=78, low=53, high=75)
    S("insert_chords", track_id="Keys", chords=prog, rhythm="deep", repeat_to_bars=16, start_beat=H_VERSE + 16,
      velocity=84, low=53, high=75)
    S("insert_chords", track_id="Keys", chords=prog, rhythm="sustain", repeat_to_bars=16, start_beat=H_BREAK,
      velocity=82, low=53, high=75)
    S("insert_chords", track_id="Keys", chords=prog, rhythm="deep", repeat_to_bars=8, start_beat=H_OUTRO,
      velocity=76, low=53, high=75)
    for a in (H_DROP, H_DROP2):
        # with the Surge sound the stabs sit under the lead (its lowest note is
        # G4): v1's stabs up to G5 masked it at 1.1-1.4 kHz
        S("insert_chords", track_id="Stabs", chords=prog, rhythm="anthem", repeat_to_bars=16, start_beat=a,
          velocity=96, low=51 if surge else 55, high=66 if surge else 79, gate=0.7)
    S("insert_chords", track_id="Pad", chords=prog, rhythm="sustain", repeat_to_bars=16, start_beat=H_DROP, velocity=80, low=48, high=72)
    S("insert_chords", track_id="Pad", chords=prog, rhythm="sustain", repeat_to_bars=8, start_beat=H_BREAK, velocity=84, low=48, high=72)
    S("insert_chords", track_id="Pad", chords=prog, rhythm="sustain", repeat_to_bars=16, start_beat=H_DROP2, velocity=82, low=48, high=72)

    # the bass: roots held under the verse, the melodic offbeat line in the drops
    roots = [0, 8, 3, 10] if scale == "minor" else [0, 9, 5, 7]
    vb = []
    for k in range(8):
        r = 36 + (tonic_pc + roots[k % 4]) % 12
        r = r - 12 if r > 44 else r
        vb.append({"pitch": r, "start_beat": H_VERSE + 4 * k + 0.5, "length_beats": 3.0, "velocity": 92})
    bass = (vb + hit_bass(tonic_pc, scale, H_BUILD, H_BUILD + 28) + hit_bass(tonic_pc, scale, H_DROP, H_BREAK)
            + hit_bass(tonic_pc, scale, H_BUILD2, H_BUILD2 + 28) + hit_bass(tonic_pc, scale, H_DROP2, H_OUTRO)
            + hit_bass(tonic_pc, scale, H_OUTRO, H_OUTRO + 16))
    S("insert_midi_notes", track_id="Bass", notes=bass)

    # the hook: call and answer, its rhythm your pons
    rhythm = hook_rhythm(groove, hook)
    hk = hit_hook(rhythm, tonic_pc, scale)
    lead = (loop(hk, H_BUILD + 16, H_DROP - 1, 16, vel=-24) + loop(hk, H_DROP, H_BREAK, 16)
            + loop(hk, H_BREAK + 16, H_BUILD2, 16, vel=-20) + loop(hk, H_BUILD2 + 16, H_DROP2 - 1, 16, vel=-18)
            + loop(hk, H_DROP2, H_OUTRO, 16))
    S("insert_midi_notes", track_id="Lead", notes=lead)
    hi = [{**n, "pitch": n["pitch"] + 12, "velocity": max(1, n["velocity"] - 10)} for n in loop(hk, H_DROP2, H_OUTRO, 16)]
    S("insert_midi_notes", track_id="Lead Hi", notes=hi)

    # the vocal: Stem sings the phrase on the last three notes of the call and of the answer
    syl = [s for w in phrase.split() for s in w.split("-")]
    k = len(syl)
    sung = sorted(hk[len(rhythm) - k:len(rhythm)] + hk[2 * len(rhythm) - k:], key=lambda n: n["beat"])

    def sung_notes(a, z, shift=0, stretch=1.0):
        out = []
        for n in loop(sung, a, z, 16):
            out.append({"beat": n["start_beat"], "beats": round(min(n["length_beats"] * stretch, 3.5), 3),
                        "pitch": n["pitch"] + shift})
        return out
    vocals, sung_by = [], vocal
    if vocal == "chops" and memo_path:
        # his own voice: the memo's syllables tuned to the sung notes, in both
        # drops and (stretched, quieter) in the break
        ch = ([{"beat": n["beat"], "pitch": n["pitch"], "beats": n["beats"]} for n in sung_notes(H_DROP, H_BREAK)]
              + [{"beat": n["beat"], "pitch": n["pitch"], "beats": n["beats"]} for n in sung_notes(H_BREAK, H_BUILD2, stretch=1.4)]
              + [{"beat": n["beat"], "pitch": n["pitch"], "beats": n["beats"]} for n in sung_notes(H_DROP2, H_OUTRO)])
        r = S("render_memo_chops", memo_path=memo_path, notes=ch, name="Vocal Chops", target_lufs=-17)
        if isinstance(r, dict) and not r.get("error"):
            vocals = [r.get("track_id") or "Vocal Chops"]
        else:
            sung_by = "none"
    elif vocal == "robot":
        S("render_vocal_chop", text=phrase, notes=sung_notes(H_DROP, H_BREAK), voice="female", layers=2,
          gate=0.92, scoop=1.0, fall=-1.5, name="Vocal")
        S("render_vocal_chop", text=phrase, notes=sung_notes(H_DROP, H_BREAK, -12), voice="male", layers=2,
          gate=0.92, scoop=1.0, fall=-1.5, name="Vocal Double")
        S("render_vocal_chop", text=phrase, notes=sung_notes(H_BREAK, H_BUILD2, stretch=1.4), voice="female", layers=1,
          gate=0.95, scoop=1.0, fall=-1.0, name="Vocal Break")
        S("render_vocal_chop", text=phrase, notes=sung_notes(H_DROP2, H_OUTRO), voice="female", layers=3,
          gate=0.92, scoop=1.0, fall=-1.5, name="Vocal Drop 2")
        S("render_vocal_chop", text=phrase, notes=sung_notes(H_DROP2, H_OUTRO, -12), voice="male", layers=2,
          gate=0.92, scoop=1.0, fall=-1.5, name="Vocal Double 2")
        vocals = ["Vocal", "Vocal Double", "Vocal Break", "Vocal Drop 2", "Vocal Double 2"]

    memo_tracks = []
    if memo_clip:
        r = S("import_audio_clip", **{**memo_clip, "beat": 0, "name": "Memo", "target_lufs": memo_clip.get("target_lufs", -16)})
        memo_tracks.append((r or {}).get("track_id") or "Memo")
        r = S("import_audio_clip", **{**memo_clip, "beat": H_BREAK + 8, "name": "Memo Echo",
                                      "target_lufs": memo_clip.get("target_lufs", -16) - 7})
        memo_tracks.append((r or {}).get("track_id") or "Memo Echo")

    S("add_riser", track_id="Riser", start_beat=H_BUILD + 8, end_beat=H_DROP, from_db=-30, noise_db=-10)
    S("add_riser", track_id="Riser", start_beat=H_BUILD2 + 8, end_beat=H_DROP2, from_db=-30, noise_db=-8)

    # space: a room and a dotted-8th delay
    S("create_bus", name="Reverb")
    S("add_effect", track_id="Reverb", effect_id="urn:dragonfly:room")
    for p_, v_ in {"Dry Level": 0, "Decay": 2.2, "Low Cut": 200}.items():
        S("set_plugin_parameter", track_id="Reverb", plugin="Dragonfly Room Reverb", parameter=p_, value=v_)
    S("create_bus", name="Delay")
    S("add_effect", track_id="Delay", effect_id="urn:ardour:a-delay")
    for p_, v_ in {"Sync BPM": 1, "Divisor": 3, "Dotted": 1, "Dry/Wet": 100, "Feedback": 35, "LPF": 5000}.items():
        S("set_plugin_parameter", track_id="Delay", plugin="ACE Delay", parameter=p_, value=v_)
    if vocals:
        S("add_send", tracks=vocals, bus_id="Reverb", level_db=-10)
    wet = [v for v in vocals if v == "Vocal Break"] + memo_tracks
    if wet:
        S("add_send", tracks=wet, bus_id="Reverb", level_db=-6)
    S("add_send", tracks=["Lead", "Lead Hi", "Keys", "Pad"], bus_id="Reverb", level_db=-14)
    S("add_send", tracks=["Lead"] + [v for v in vocals if v in ("Vocal", "Vocal Drop 2", "Vocal Break", "Vocal Chops")],
      bus_id="Delay", level_db=-12 if surge else -16)

    # the music bus: chords and lead filtered as one through the builds
    S("create_bus", name="Music", tracks=["Keys", "Stabs", "Pad", "Lead", "Lead Hi"])
    S("add_filter_sweep", track_id="Music", kind="lowpass", resonance=1.4, sweeps=[
        {"start_beat": H_INTRO, "end_beat": H_VERSE, "from_hz": 700, "to_hz": 2500},
        {"start_beat": H_VERSE, "end_beat": H_BUILD, "from_hz": 2500, "to_hz": 6000},
        {"start_beat": H_BUILD, "end_beat": H_DROP - 0.5, "from_hz": 1200, "to_hz": 18000, "curve": "ease_in"},
        {"start_beat": H_BREAK, "end_beat": H_BREAK + 4, "from_hz": 18000, "to_hz": 3000},
        {"start_beat": H_BUILD2, "end_beat": H_DROP2 - 0.5, "from_hz": 1200, "to_hz": 18000, "curve": "ease_in"},
        {"start_beat": H_OUTRO + 8, "end_beat": H_END, "from_hz": 18000, "to_hz": 900}])
    # a half beat of air before each drop
    # (the gap rides each track's gain lane, so a gained track's lane carries its level:
    # a fixed set_track_gain on an automated fader is refused)
    gains = {"Drums": 0, "Beatbox": -6, "Hats": -12, "Bass": -2, "Keys": -7, "Stabs": -10, "Pad": -14,
             "Lead": 3, "Lead Hi": -6, "Vocal": -1, "Vocal Double": -7, "Vocal Break": -3,
             "Vocal Drop 2": -1, "Vocal Double 2": -7}
    if surge:
        gains = dict(HIT_GAINS_SURGE)
    gains = {t: g for t, g in gains.items() if not t.startswith("Vocal") or t in vocals}
    for t in ["Music", "Bass", "Beatbox"]:
        base = gains.pop(t, 0)
        gap = [{"beat": 0, "value": base}]
        for d in (H_DROP, H_DROP2):
            gap += [{"beat": d - 0.52, "value": base}, {"beat": d - 0.5, "value": -40},
                    {"beat": d - 0.02, "value": -40}, {"beat": d, "value": base}]
        S("write_automation", track_id=t, parameter="gain", points=gap)

    # the pump: bass and music duck under the kick
    for a, b in ((H_VERSE, H_BREAK), (H_BUILD2, H_END)):
        S("add_sidechain_pump", track_id="Bass", kick_track_id="Drums", start_beat=a, end_beat=b, depth_db=6, release_beats=0.45)
    for a, b in ((H_DROP, H_BREAK), (H_DROP2, H_OUTRO)):
        S("add_sidechain_pump", track_id="Music", kick_track_id="Drums", start_beat=a, end_beat=b, depth_db=3, release_beats=0.5)
    S("set_plugin_parameter", track_id="Bass", plugin="Stereo Balance Control", parameter="Channel Assignment", value=4)
    if not surge:              # Surge's patches carry their own chorus / delay
        S("add_effect", track_id="Lead", effect_id="Calf Multi Chorus")
    else:
        for t, bands in HIT_TONE_EQ.items():
            if t in ("Drums", "Beatbox", "Hats", "Lead") or t in vocals:
                S("add_eq", track_id=t, bands=bands)
    S("add_compressor", track_id="Drums", character="punch")

    # balance: lead and vocal on top, kick and bass under them
    for t, db in gains.items():
        S("set_track_gain", track_id=t, gain_db=db)
    D = HIT_DRIVE_SURGE if surge else HIT_DRIVE
    S("add_master_chain", drive_db=D["pre"])
    S("write_automation", track_id="Master", parameter="plugin", plugin=HIT_LIMITER,
      plugin_parameter="Input Gain", points=hit_drive_points(D))
    S("write_automation", track_id="Master", parameter="gain", points=[
        {"beat": H_END - 12, "value": 0}, {"beat": H_END, "value": -14}, {"beat": H_END + 4, "value": -90}])
    for name, beat in HIT_SECTIONS:
        S("add_marker", name=name, beat=beat)
    spb = 60.0 / bpm

    def mmss(b):
        s = b * spb
        return f"{int(s // 60)}:{s % 60:04.1f}"
    return {"structure": "hit", "progression": prog, "bpm": bpm, "calls": len(calls), "errors": errors,
            "first_action_id": first_action[0] if first_action else None,
            "hook_rhythm_beats": rhythm, "hook": [FLATS[n["pitch"] % 12] + str(n["pitch"] // 12 - 1) for n in hk],
            "phrase": phrase, "lead_notes": len(lead) + len(hi), "bass_notes": len(bass),
            "sound": "surge" if surge else "stock", "vocal": sung_by, "vocal_tracks": vocals,
            "instruments": {k: (v or {}).get("preset") for k, v in I.items()},
            "memo_tracks": memo_tracks,
            "sections": [{"name": n, "beat": b, "time": mmss(b)} for n, b in HIT_SECTIONS] +
                        [{"name": "End", "beat": H_END, "time": mmss(H_END)}],
            "end_beat": H_END}
