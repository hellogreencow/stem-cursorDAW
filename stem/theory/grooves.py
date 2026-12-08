"""Drum grooves that play like a drum machine programmed by a producer.

The original presets in pattern_maker are one bar of on/off steps at one
velocity, looped: a correct beat that sounds like a metronome. These
grooves carry what makes house and its cousins move:

* closed hats on the 16ths around the open hat (never on it: the two
  share a choke group on a drum machine, so a closed hat on the off-beat
  would cut the open one dead);
* velocity per step (accented off-beat hats, soft in-between 16ths, ghost
  claps and rims), with a small seeded spread so no two bars are identical;
* swing on the in-between 16ths (MPC-style percent: 50 is straight, 54-58
  the deep house shuffle), never on the kick;
* phrasing: over each 8 bars the perc answers itself every other bar, bar 4
  gets a small turnaround and bar 8 a fill, so 8 bars are not one bar
  copied eight times;
* lanes you can leave out (``parts``), so an intro can start with kick and
  shaker and add the hats later, and a breakdown can drop the kick.

Notes use General MIDI drum numbers, which AVL Drumkits, GMSynth and Stem's
drumkv1 house kits all play.
"""
import random
from typing import Dict, List, Optional

DRUMS = {
    "kick": 36, "kick2": 35, "rim": 37, "snare": 38, "clap": 39, "snare2": 40,
    "hat": 42, "pedal_hat": 44, "open_hat": 46, "crash": 49, "ride": 51,
    "tambourine": 54, "cowbell": 56, "bongo_hi": 60, "bongo_lo": 61,
    "conga_mute": 62, "conga_hi": 63, "conga_lo": 64, "shaker": 82, "clave": 75,
    # Stem's house kits put synthesized FX here (stem/kits.py); a GM kit
    # plays a splash and a second crash instead
    "reverse_crash": 55, "impact": 57,
    # toms (GM numbers). Stem's moombahton kit plays tuned, boomy
    # synthesized toms here, the kind moombahton and dancehall fills use.
    "tom_floor": 41, "tom_lo": 45, "tom_mid": 47, "tom_hi": 50,
    # Stem's moombahton kit: a synthesized air horn (no sample) on the
    # vibraslap note; a GM kit plays a vibraslap
    "air_horn": 58, "air_horn_short": 59,
    # agogo bells (GM). Stem's afro house kit plays the bells of the dunun
    # drums (sangban high, dununba low) here: West African bell, not a cowbell
    "agogo_hi": 67, "agogo_lo": 68,
}


def _s(text: str) -> List[int]:
    """'x...X...x.o.' -> velocities: X 118, x 100, o 72, g 50 (ghost), . 0;
    digits 1-9 are velocity tenths (5 = 50... 9 = 90)."""
    table = {"X": 118, "x": 100, "o": 72, "g": 50, ".": 0, "-": 0}
    out = []
    for ch in text.replace(" ", "").replace("|", ""):
        out.append(int(ch) * 10 + 5 if ch.isdigit() else table[ch])
    return out


# Each style: lane -> 16-step velocity strings, an optional "B" answer for
# even bars, a default swing (percent) and the phrase moves.
GROOVES: Dict[str, dict] = {
    "deep_house": {
        "about": "four on the floor, clap on 2 and 4, open hat on every off-beat, "
                 "shuffled 16th closed hats and shaker, rim and conga ghosts",
        "swing": 56,
        "lanes": {
            "kick":      _s("X... X... X... X..."),
            "clap":      _s(".... X... .... X..."),
            "open_hat":  _s("..x. ..x. ..x. ..x."),
            "hat":       _s(".4.o .4.o .5.o .4.o"),
            "shaker":    _s("5o4o 5o4o 5o4o 5o4o"),
            "rim":       _s(".... ...g .g.. ...."),
            "conga_hi":  _s(".... .... ...o ..g."),
        },
        "answer": {   # even bars: the perc answers instead of repeating
            "rim":       _s("...g .... .g.. ..g."),
            "conga_hi":  _s(".... ..g. .... o..."),
            "conga_lo":  _s(".... .... ..o. ...."),
        },
    },
    "deep_house_minimal": {
        "about": "intro / DJ-friendly: kick, shaker and a rim, nothing on top",
        "swing": 56,
        "lanes": {
            "kick":   _s("X... X... X... X..."),
            "shaker": _s("5o4o 5o4o 5o4o 5o4o"),
            "rim":    _s(".... ..g. .... ..g."),
        },
        "answer": {"rim": _s(".... ..g. ...g ...."),},
    },
    "deep_house_shuffle": {
        "about": "busier late-night groove: deep_house plus bongos, congas and "
                 "tambourine 16ths, a ghost kick before beat 3",
        "swing": 57,
        "lanes": {
            "kick":       _s("X... X... X... X..."),
            "kick2":      _s(".... .... ...g ...."),
            "clap":       _s(".... X... .... X..g"),
            "open_hat":   _s("..x. ..x. ..x. ..x."),
            "hat":        _s(".4.o .4.o .5.o .4.o"),
            "tambourine": _s("4.o. 4.o. 4.o. 4.o."),
            "bongo_hi":   _s("...g ..o. .g.. ..o."),
            "bongo_lo":   _s(".... o... ..g. o..."),
            "conga_hi":   _s(".g.. ...o .... .g.o"),
        },
        "answer": {
            "bongo_hi": _s(".g.. ..o. ...g ..o."),
            "conga_lo": _s(".... ...o .... o..."),
        },
    },
    "deep_house_break": {
        "about": "breakdown: no kick, claps and hats keep time, shaker and congas",
        "swing": 56,
        "lanes": {
            "clap":     _s(".... o... .... o..."),
            "hat":      _s(".4.o .4.o .4.o .4.o"),
            "open_hat": _s("..o. ..o. ..o. ..o."),
            "shaker":   _s("5o4o 5o4o 5o4o 5o4o"),
            "conga_hi": _s(".... .... ...o ..g."),
        },
    },
    # French house: heavier and straighter than deep house. Clap and snare
    # stacked on 2 and 4, driving straight 16th closed hats with accents,
    # open hat on every off-beat, a ghost snare answering every other bar.
    "french_house": {
        "about": "heavy French house / filter house drive: punchy four on the floor, "
                 "clap + snare on 2 and 4, straight driving 16th hats, open hats on "
                 "the off-beats, ghost snares in the answer bars",
        "swing": 52,
        "lanes": {
            "kick":     _s("X... X... X... X..."),
            "clap":     _s(".... X... .... X..."),
            "snare":    _s(".... x... .... x..."),
            "open_hat": _s("..x. ..x. ..x. ..x."),
            "hat":      _s("x5o6 x5o6 x5o6 x5o7"),
            "shaker":   _s("4.4. 4.4. 4.4. 4.4."),
        },
        "answer": {
            "snare":    _s(".... x... ...g x..g"),
            "kick2":    _s(".... .... .... ..g."),
        },
    },
    "french_house_break": {
        "about": "French house breakdown: no kick, a soft clap on 2 and 4, quiet "
                 "16th hats; the tension is left to the filter and the riser",
        "swing": 52,
        "lanes": {
            "clap":     _s(".... o... .... o..."),
            "hat":      _s("4.5. 4.5. 4.5. 4.6."),
            "open_hat": _s(".... .... .... ..o."),
        },
    },
    # Moombahton / dancehall (Mad Decent, Major Lazer energy), 100-110 bpm:
    # four on the floor under the dembow (the reggaeton "boom-ch-boom-chick":
    # snare on the last 16th of beat 1 and the and of 2, twice a bar), a big
    # clap on 2 and 4, straight shaker 16ths, rim and conga ghosts, tuned toms
    # answering. Bar 4 turns around on the toms, bar 8 is a tom fill.
    "moombahton": {
        "about": "moombahton / Major Lazer bounce at 100-110 bpm: four on the floor, dembow "
                 "snare (x..x..x. twice a bar), big clap on 2 and 4, straight shaker 16ths, "
                 "rim and conga ghosts, tom answers, a tom fill every 8 bars",
        "swing": 51,
        "lanes": {
            "kick":     _s("X... X... X... X..."),
            "snare":    _s("...x ..o. ...x ..o."),
            "clap":     _s(".... X... .... X..."),
            "hat":      _s("4.x. 4.x. 4.x. 4.x."),
            "shaker":   _s("5o4o 5o4o 5o4o 5o4o"),
            "rim":      _s(".... ...g .g.. ...."),
            "conga_hi": _s("..g. .... ..o. .o.."),
        },
        "answer": {
            "snare":    _s("...x ..o. ...x .gx."),
            "tom_hi":   _s(".... .... .... ...o"),
            "conga_lo": _s(".... ...o .... ...."),
        },
        "turn": {      # bar 4: the toms pick up into bar 5
            "tom_mid":  _s(".... .... .... ..o."),
            "tom_lo":   _s(".... .... .... ...x"),
        },
        "fill": {      # bar 8: half a bar of dembow, then the toms roll down
            "snare":    _s("...x ..o. .... ...."),
            "clap":     _s(".... X... .... ...."),
            "hat":      _s("4.x. 4.x. .... ...."),
            "tom_hi":   _s(".... .... x.x. ...."),
            "tom_mid":  _s(".... .... ...x x..."),
            "tom_lo":   _s(".... .... .... .xxX"),
            "conga_hi": _s(".... .... .... ...."),
        },
    },
    "dembow": {
        "about": "plain reggaeton dembow (90-100 bpm): kick on every beat, snare "
                 "x..x..x. twice a bar, 8th hats; the skeleton under moombahton",
        "swing": 50,
        "lanes": {
            "kick":  _s("X... X... X... X..."),
            "snare": _s("...x ..x. ...x ..x."),
            "hat":   _s("x.o. x.o. x.o. x.o."),
        },
    },
    "moombahton_break": {
        "about": "half-time moombahton breakdown: one kick a bar, a big clap on 3, the "
                 "dembow as soft rims, shaker and quiet 8th hats; space for chords and "
                 "a vocal chop",
        "swing": 51,
        "lanes": {
            "kick":   _s("X... .... .... ...."),
            "clap":   _s(".... .... X... ...."),
            "rim":    _s("...o ..g. ...o ..g."),
            "shaker": _s("4g4g 4g4g 4g4g 4g4g"),
            "hat":    _s("..4. ..4. ..4. ..4."),
        },
        "answer": {"kick": _s("X... .... .... ..o."),
                   "tom_lo": _s(".... .... .... o..."),},
        "fill": {"clap": _s(".... .... X... ..xX"), "tom_mid": _s(".... .... ..o. o..."),},
    },
    # A snare roll that accelerates: eighths for the first half of its bars,
    # sixteenths for the next quarter, thirty-seconds for the last quarter,
    # snare and clap stacked, crescendo from ghost to full; no kick, and the
    # last beat empty (the breath before the drop). Built in _roll_notes.
    # Afro house (Keinemusic / Rampa / &ME territory, 2026-11-03): a tight
    # four on the floor under hand percussion that talks. Swung 16ths on the
    # shaker and the in-between hand hits; a rim on a 3-3-2 clave; the congas
    # CALL on odd bars and the bongos ANSWER on even bars (the conga rests),
    # a tom turnaround on bar 4 and a tom run down on bar 8. Kept sparse:
    # the space between hits is the groove. Meant for the Stem Afro House
    # Kit (djembes on the conga notes, dunun heads on the toms, dunun bells
    # on the agogo notes), but any GM kit plays it.
    "afro_house": {
        "about": "tight four on the floor, soft clap on 2 and 4, off-beat hat, swung "
                 "shaker 16ths, 3-3-2 rim clave, congas call / bongos answer, tom fills",
        "swing": 57,
        "lanes": {
            "kick":      _s("X... X... X... X..."),
            "clap":      _s(".... o... .... o..."),
            "hat":       _s("..o. ..o. ..o. ..o."),
            "shaker":    _s("5o4o 5o4o 5o4o 5o4o"),
            "rim":       _s("o..o ..o. ..o. o..."),
            "conga_hi":  _s(".... ..x. .o.x ...."),
            "conga_lo":  _s(".... .... .... ..o."),
            "conga_mute": _s("...g .... ...g ...."),
        },
        "answer": {   # even bars: the congas rest, the bongos answer
            "conga_hi":  _s(".... .... .... ...."),
            "conga_lo":  _s(".... .... .... ...."),
            "bongo_hi":  _s(".... ..o. o..o ...."),
            "bongo_lo":  _s(".... .... ..o. o.o."),
        },
        "turn": {     # bar 4: a short tom turnaround
            "tom_mid":   _s(".... .... ..o. o..."),
            "tom_lo":    _s(".... .... .... ..o."),
        },
        "fill": {     # bar 8: the toms run down into the next phrase
            "tom_hi":    _s(".... .... o.o. ...."),
            "tom_mid":   _s(".... .... ...o o..."),
            "tom_lo":    _s(".... .... .... .xo."),
            "tom_floor": _s(".... .... .... ...x"),
            "conga_hi":  _s(".... ..x. .... ...."),
        },
    },
    "afro_house_minimal": {
        "about": "intro / outro: kick, swung shaker, the rim clave, a ghost hat; "
                 "nothing that talks yet",
        "swing": 57,
        "lanes": {
            "kick":   _s("X... X... X... X..."),
            "shaker": _s("5o4o 5o4o 5o4o 5o4o"),
            "rim":    _s("g..g ..g. ..g. g..."),
            "hat":    _s("..g. ..g. ..g. ..g."),
        },
        "answer": {"rim": _s("g..g ..g. ...g ..g.")},
    },
    "afro_house_tribal": {
        "about": "peak: afro_house plus the dunun bells (a 3-3-2 bell over the "
                 "four), a busier conga call and a low conga every bar",
        "swing": 58,
        "lanes": {
            "kick":      _s("X... X... X... X..."),
            "clap":      _s(".... o... .... o..."),
            "hat":       _s("..o. ..o. ..o. ..o."),
            "shaker":    _s("6o5o 6o5o 6o5o 6o5o"),
            "rim":       _s("o..o ..o. ..o. o..."),
            "agogo_hi":  _s("o..o ..o. ..o. o..."),
            "agogo_lo":  _s(".... o... .... ..o."),
            "conga_hi":  _s("...g ..x. .o.x ..o."),
            "conga_lo":  _s(".... .... ..o. ..o."),
            "conga_mute": _s(".g.g .... ...g ...."),
        },
        "answer": {
            "conga_hi":  _s("...g .... .... ...."),
            "bongo_hi":  _s(".... ..o. o..o .o.."),
            "bongo_lo":  _s(".... .... ..o. o.o."),
            "agogo_lo":  _s(".... o... ..o. ...."),
        },
        "turn": {
            "tom_mid":   _s(".... .... ..o. o..."),
            "tom_lo":    _s(".... .... .... ..o."),
        },
        "fill": {
            "tom_hi":    _s(".... .... o.o. ...."),
            "tom_mid":   _s(".... .... ...o o..."),
            "tom_lo":    _s(".... .... .... .xo."),
            "tom_floor": _s(".... .... .... ...x"),
        },
    },
    "afro_house_break": {
        "about": "breakdown: no kick, no clap: the swung shaker and a soft conga "
                 "call and answer under the pad and the chant",
        "swing": 57,
        "lanes": {
            "shaker":    _s("5o4o 5o4o 5o4o 5o4o"),
            "conga_hi":  _s(".... ..o. ...o ...."),
        },
        "answer": {
            "conga_hi":  _s(".... .... .... ...."),
            "bongo_hi":  _s(".... ..g. g..g ...."),
        },
    },
    "snare_roll": {"about": "build: snare + clap roll accelerating 8ths -> 16ths -> "
                            "32nds with a crescendo, no kick, last beat empty",
                   "swing": 50, "roll": True, "lanes": {}},
    # A build: claps getting denser over its bars (quarters, eighths,
    # sixteenths), crescendo, open hats on the off-beats; ends with a gap.
    "house_build": {"about": "builds into a drop: a clap roll that doubles in "
                             "speed with a crescendo; leaves the last beat empty",
                    "swing": 50, "build": True, "lanes": {}},
}

PHRASE_FILL_LAST = {   # bar 8 of a phrase: the last beat becomes a fill
    "clap":     _s(".... .... .... o.xX"),
    "open_hat": _s("..x. ..x. ..x. ...."),
    "conga_hi": _s(".... .... ..o. .o.o"),
    "conga_lo": _s(".... .... .... o.o."),
}
PHRASE_TURN = {        # bar 4: a small turnaround
    "open_hat": _s("..x. ..x. ..x. ..xo"),
    "rim":      _s(".... ...g .g.. .g.g"),
}


def styles() -> List[str]:
    return list(GROOVES)


def _build_bars(bars: int, bar_steps: int):
    """The house_build roll: (step, lane, velocity) per bar."""
    out = []
    for b in range(bars):
        frac = (b + 1) / bars
        if bars == 1:
            stride = 1
        else:
            stride = 4 if frac <= 0.5 else 2 if frac < 1 else 1
        hits = []
        for st in range(0, bar_steps, stride):
            if b == bars - 1 and st >= bar_steps - 4:
                continue                    # the gap before the drop
            pos = (b * bar_steps + st) / (bars * bar_steps)
            hits.append((st, "clap", int(60 + 60 * pos)))
        for st in range(2, bar_steps, 4):
            if not (b == bars - 1 and st >= bar_steps - 4):
                hits.append((st, "open_hat", int(70 + 30 * frac)))
        out.append(hits)
    return out


def _roll_notes(bars: int, beats_per_bar: int = 4, gap_beats: float = 1.0) -> list:
    """(start_beat, lane, velocity) for snare_roll: the grid halves as the
    roll goes, 8ths -> 16ths -> 32nds; velocity rises 46 -> 124."""
    total = bars * beats_per_bar
    end = total - gap_beats
    half, three_q = total * 0.5, total * 0.75
    if bars == 1:
        half, three_q = total * 0.25, total * 0.5
    out, t = [], 0.0
    while t < end - 1e-9:
        step = 0.5 if t < half - 1e-9 else 0.25 if t < three_q - 1e-9 else 0.125
        v = int(round(46 + (124 - 46) * (t / max(end, 1e-9)) ** 1.3))
        out.append((round(t, 4), "snare", v))
        if step >= 0.25 or int(round(t / 0.125)) % 2 == 0:
            out.append((round(t, 4), "clap", max(1, v - 18)))
        t += step
    return out


def groove_notes(style: str, bars: int = 4, swing: Optional[float] = None,
                 phrasing: bool = True, parts: Optional[List[str]] = None,
                 exclude: Optional[List[str]] = None, seed: int = 0,
                 bar_steps: int = 16, spread: int = 6) -> dict:
    """{"notes": [{pitch, start_beat, length_beats, velocity, channel}],
    "swing": percent used, "lanes": [...]}. Beats are relative (0 = start)."""
    if style not in GROOVES:
        raise ValueError(f"unknown groove {style!r}; one of {', '.join(GROOVES)}")
    g = GROOVES[style]
    sw = g.get("swing", 50) if swing is None else swing
    if sw <= 1:                      # a fraction: 0.56 means 56 %
        sw = round(sw * 100, 2)
    if not 50 <= sw <= 75:
        raise ValueError(f"swing is a percent from 50 (straight) to 75, got {sw:g}")
    delay = (sw - 50) / 100 * 0.5    # beats added to every in-between 16th
    rng = random.Random(seed)
    lanes = dict(g["lanes"])
    known = (set(lanes) | set(g.get("answer", {})) | set(PHRASE_FILL_LAST) | set(PHRASE_TURN)
             | set(g.get("fill", {})) | set(g.get("turn", {})))
    for p in (parts or []) + (exclude or []):
        if p not in DRUMS:
            raise ValueError(f"unknown drum {p!r}; lanes are {', '.join(DRUMS)}")
    keep = (lambda lane: lane in parts) if parts else (lambda lane: True)
    drop = set(exclude or [])
    notes = []
    if g.get("roll"):
        for start, lane, v in _roll_notes(bars, bar_steps // 4):
            if not keep(lane) or lane in drop:
                continue
            notes.append({"pitch": DRUMS[lane], "start_beat": start,
                          "length_beats": 0.1, "velocity": max(1, min(127, v)),
                          "channel": 9})
        notes.sort(key=lambda n: (n["start_beat"], n["pitch"]))
        used = sorted({k for k in DRUMS if any(n["pitch"] == DRUMS[k] for n in notes)})
        return {"notes": notes, "swing": 50.0, "lanes": used}
    build = _build_bars(bars, bar_steps) if g.get("build") else None
    for b in range(bars):
        if build is not None:
            hits = build[b]
        else:
            pos = b % 8
            bar = {k: v for k, v in lanes.items()}
            if phrasing and pos % 2 == 1:
                bar.update(g.get("answer", {}))
            if phrasing and pos == 3 and bars > 4:
                if "turn" in g:            # the style's own turnaround
                    bar.update(g["turn"])
                else:
                    bar.update({k: v for k, v in PHRASE_TURN.items()
                                if k in bar or k == "open_hat"})
            if phrasing and pos == 7 and bars >= 8:
                if "fill" in g:            # the style's own fill (e.g. toms)
                    bar.update(g["fill"])
                else:
                    for k, v in PHRASE_FILL_LAST.items():
                        if k in bar or k in ("clap", "open_hat"):
                            bar[k] = v
            # a closed hat on the same 16th as an open one would choke it dead
            if "open_hat" in bar:
                for lane in ("hat", "pedal_hat"):
                    if lane in bar:
                        bar[lane] = [0 if o else c for c, o in
                                     zip(bar[lane], bar["open_hat"])]
            hits = []
            for lane, vels in bar.items():
                for st, v in enumerate(vels[:bar_steps]):
                    if v:
                        hits.append((st, lane, v))
        for st, lane, v in hits:
            if not keep(lane) or lane in drop or lane not in DRUMS:
                continue
            start = b * bar_steps / 4 + st / 4
            if st % 2 == 1:
                start += delay
            if lane in ("kick", "kick2"):
                vel = v + rng.randint(-2, 2)          # the kick stays solid
            else:
                vel = v + rng.randint(-spread, spread)
            length = 0.5 if lane in ("open_hat", "crash", "ride") else 0.2
            notes.append({"pitch": DRUMS[lane], "start_beat": round(start, 4),
                          "length_beats": length,
                          "velocity": max(1, min(127, vel)), "channel": 9})
    notes.sort(key=lambda n: (n["start_beat"], n["pitch"]))
    used = sorted({k for k in DRUMS if any(n["pitch"] == DRUMS[k] for n in notes)})
    return {"notes": notes, "swing": sw, "lanes": used}
