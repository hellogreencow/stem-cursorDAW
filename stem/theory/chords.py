"""Chord symbols, voicings and chord rhythms for the keys a groove needs.

``insert_chord_progression`` knows a handful of named progressions in plain
triads and sevenths. House, soul, jazz and R&B harmony lives in chord
symbols — Am9, Dm11, Fmaj7#11, C6/9, E7#9 — voiced in the middle of the
keyboard without the root (the bass has it) and moving by the smallest
steps from one chord to the next. This module reads those symbols, voices
them that way, and lays them out in a rhythm (sustained pads, syncopated
house stabs, off-beat chops, pushed changes).
"""
import itertools
import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

NOTE_INDEX = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}

# quality word -> intervals above the root (semitones). Longest names first
# when matching, so "maj7#11" is not read as "maj7" + junk.
QUALITIES = {
    "": (0, 4, 7), "maj": (0, 4, 7), "M": (0, 4, 7),
    "m": (0, 3, 7), "min": (0, 3, 7), "-": (0, 3, 7),
    "dim": (0, 3, 6), "aug": (0, 4, 8), "+": (0, 4, 8),
    "sus2": (0, 2, 7), "sus4": (0, 5, 7), "sus": (0, 5, 7),
    "5": (0, 7),
    "6": (0, 4, 7, 9), "m6": (0, 3, 7, 9),
    "6/9": (0, 4, 7, 9, 14), "69": (0, 4, 7, 9, 14),
    "m6/9": (0, 3, 7, 9, 14), "m69": (0, 3, 7, 9, 14),
    "7": (0, 4, 7, 10), "maj7": (0, 4, 7, 11), "M7": (0, 4, 7, 11),
    "m7": (0, 3, 7, 10), "min7": (0, 3, 7, 10), "-7": (0, 3, 7, 10),
    "mmaj7": (0, 3, 7, 11), "m(maj7)": (0, 3, 7, 11),
    "dim7": (0, 3, 6, 9), "m7b5": (0, 3, 6, 10), "ø": (0, 3, 6, 10),
    "7sus4": (0, 5, 7, 10), "7sus": (0, 5, 7, 10), "9sus4": (0, 5, 7, 10, 14),
    "9sus": (0, 5, 7, 10, 14),
    "add9": (0, 4, 7, 14), "madd9": (0, 3, 7, 14), "add11": (0, 4, 7, 17),
    "9": (0, 4, 7, 10, 14), "maj9": (0, 4, 7, 11, 14), "M9": (0, 4, 7, 11, 14),
    "m9": (0, 3, 7, 10, 14), "min9": (0, 3, 7, 10, 14), "-9": (0, 3, 7, 10, 14),
    "mmaj9": (0, 3, 7, 11, 14),
    "11": (0, 7, 10, 14, 17), "m11": (0, 3, 7, 10, 14, 17), "min11": (0, 3, 7, 10, 14, 17),
    "maj11": (0, 4, 7, 11, 14, 17),
    "13": (0, 4, 7, 10, 14, 21), "maj13": (0, 4, 7, 11, 14, 21),
    "m13": (0, 3, 7, 10, 14, 21),
}
# alterations that may follow a quality: (regex, semitone to add, semitone to drop)
ALTERATIONS = (
    ("#11", 18, 17), ("b9", 13, 14), ("#9", 15, None), ("b13", 20, 21),
    ("#5", 8, 7), ("b5", 6, 7), ("add9", 14, None), ("add11", 17, None),
    ("add13", 21, None),
)
_QUAL_KEYS = sorted(QUALITIES, key=len, reverse=True)


@dataclass
class ChordSymbol:
    text: str
    root: int                 # pitch class 0-11
    intervals: Tuple[int, ...]
    bass: Optional[int] = None  # pitch class of a slash bass, e.g. C/E -> 4

    @property
    def minor(self) -> bool:
        return 3 in self.intervals and 4 not in self.intervals

    def tone(self, kind: str) -> int:
        """Semitones above the root of a chord tone by role, for basslines:
        'third', 'fifth', 'seventh' fall back to the octave when absent."""
        iv = set(i % 12 for i in self.intervals)
        if kind == "third":
            return 3 if 3 in iv else 4 if 4 in iv else 7
        if kind == "fifth":
            return 7 if 7 in iv else 6 if 6 in iv else 8 if 8 in iv else 12
        if kind == "seventh":
            return 10 if 10 in iv else 11 if 11 in iv else 9 if 9 in iv else 12
        return 0


def parse_chord(text: str) -> ChordSymbol:
    """'Am9' -> A minor 9; 'Fmaj7#11', 'C6/9', 'Dm11', 'Bb13', 'E7#9',
    'G/B' (slash bass). Raises ValueError naming what it could not read."""
    s = text.strip().replace("♯", "#").replace("♭", "b").replace("Δ", "maj")
    m = re.match(r"^([A-Ga-g])([#b]?)(.*)$", s)
    if not m:
        raise ValueError(f"not a chord symbol: {text!r} (expected e.g. Am9, Fmaj7, C6/9)")
    root = (NOTE_INDEX[m.group(1).upper()] + {"#": 1, "b": -1, "": 0}[m.group(2)]) % 12
    rest = m.group(3)
    bass = None
    # slash bass: a trailing /<note>, but 6/9 is a quality
    sm = re.match(r"^(.*?)/([A-Ga-g][#b]?)$", rest)
    if sm and not rest.endswith("6/9"):
        rest, b = sm.group(1), sm.group(2)
        bass = (NOTE_INDEX[b[0].upper()] + {"#": 1, "b": -1}.get(b[1:], 0)) % 12
    rest = rest.replace("(", "").replace(")", "") if rest not in ("m(maj7)",) else rest
    qual = next((q for q in _QUAL_KEYS if rest.startswith(q)), None)
    if qual is None:
        raise ValueError(f"unknown chord quality in {text!r}")
    ivs = list(QUALITIES[qual])
    tail = rest[len(qual):]
    while tail:
        for alt, add, drop in ALTERATIONS:
            if tail.startswith(alt):
                if drop is not None and drop in ivs:
                    ivs.remove(drop)
                if add not in ivs:
                    ivs.append(add)
                tail = tail[len(alt):]
                break
        else:
            raise ValueError(f"cannot read {tail!r} in chord {text!r}")
    if qual in ("7", "maj7", "m7", "9", "maj9", "m9") and any(
            a in rest for a in ("#11", "b9", "#9", "b13")):
        pass
    return ChordSymbol(text=text.strip(), root=root, intervals=tuple(sorted(set(ivs))),
                       bass=bass)


def parse_progression(text: str, beats_per_bar: float = 4.0) -> List[Tuple[ChordSymbol, float, float]]:
    """'Am9 | Dm9 | Fmaj7 Em7 | Dm9' -> [(chord, start_beat, length)].
    Bars are split by '|'; chords inside a bar share it evenly. A bar of
    '%' (or '-') repeats the previous bar's chord. No bars marked: one
    chord per bar."""
    text = text.strip()
    bars = [b.strip() for b in text.split("|")] if "|" in text else text.split()
    out, beat, prev = [], 0.0, None
    for bar in bars:
        if not bar:
            continue
        names = bar.split()
        if names in (["%"], ["-"]):
            if prev is None:
                raise ValueError("'%' needs a chord before it")
            names = [prev.text]
        chords = [parse_chord(n) for n in names]
        each = beats_per_bar / len(chords)
        for i, c in enumerate(chords):
            out.append((c, beat + i * each, each))
        prev = chords[-1]
        beat += beats_per_bar
    if not out:
        raise ValueError("no chords given")
    return out


# --------------------------------------------------------------- voicing

def _candidates(pcs, lo, hi):
    return [[p for p in range(lo, hi + 1) if p % 12 == pc] for pc in pcs]


def voice(chord: ChordSymbol, previous: Optional[List[int]] = None,
          low: int = 50, high: int = 74, rootless: bool = True,
          max_notes: int = 5, center: int = 62) -> List[int]:
    """A keyboard voicing in [low, high]: one note per chord tone (the root
    left to the bass when rootless and the chord has five or more tones,
    the fifth dropped next when there are too many), chosen to move the
    least from ``previous`` and to keep close intervals out of the low end,
    where they turn to mud."""
    ivs = list(chord.intervals)
    pcs = [(chord.root + i) % 12 for i in ivs]
    # drop in order of least colour: root (if rootless), fifth, 11th over a major 3rd
    order = []
    if rootless and len(set(pcs)) >= 5:
        order.append(chord.root % 12)
    if (chord.root + 7) % 12 in pcs and len(set(pcs)) > 3:
        order.append((chord.root + 7) % 12)
    keep = list(dict.fromkeys(pcs))
    for pc in order:
        if len(keep) > max_notes or (pc == chord.root % 12 and rootless):
            if pc in keep and len(keep) > 3:
                keep.remove(pc)
    while len(keep) > max_notes:
        keep.remove((chord.root + 7) % 12 if (chord.root + 7) % 12 in keep else keep[-1])
    cands = _candidates(keep, low, high)
    if any(not c for c in cands):
        raise ValueError(f"cannot voice {chord.text} between {low} and {high}")
    best, best_score = None, None
    for combo in itertools.product(*cands):
        v = sorted(combo)
        if len(set(v)) < len(v):
            continue
        span = v[-1] - v[0]
        if span > 19:
            continue
        score = 0.0
        if previous:
            pv = sorted(previous)
            # voice leading: each note to its nearest previous note
            score += sum(min(abs(n - p) for p in pv) for n in v) * 1.0
            score += abs(v[-1] - pv[-1]) * 0.5          # a smooth top line
        else:
            score += abs((v[0] + v[-1]) / 2 - center) * 0.8
        if len(v) > 2 and v[-1] - v[-2] == 1:
            score += 3                                   # a rub on the top voice pokes out
        for a, b in zip(v, v[1:]):
            if a < 55 and b - a < 3:
                score += 6                               # low cluster: mud
            if b - a == 1:
                score += 1.5                             # a minor 2nd rubs
            if b - a > 7:
                score += (b - a - 7) * 1.5               # a hole in the voicing
        if span < 7:
            score += 3                                   # too tight to sound lush
        if best_score is None or score < best_score:
            best, best_score = v, score
    return best


# ---------------------------------------------------------------- rhythm

# (beat within the bar, length in beats, velocity scale)
CHORD_RHYTHMS = {
    "sustain": [(0.0, 4.0, 1.0)],
    "half": [(0.0, 2.0, 1.0), (2.0, 2.0, 0.9)],
    # the classic house organ / piano stab: 1, the a of 1, the & of 2,
    # the e of 3... answered on the & of 4
    "stabs": [(0.0, 0.4, 1.0), (0.75, 0.25, 0.8), (1.5, 0.4, 0.92),
              (2.25, 0.25, 0.78), (3.0, 0.4, 0.9), (3.5, 0.25, 0.8)],
    # deep house chords on the off-beat 8ths, short, under the open hat
    "offbeat": [(0.5, 0.3, 0.95), (1.5, 0.3, 0.85), (2.5, 0.3, 0.92), (3.5, 0.3, 0.85)],
    # a long chord answered by a short push into the next bar
    "deep": [(0.0, 1.6, 1.0), (1.75, 0.5, 0.8), (2.5, 0.75, 0.88), (3.5, 0.4, 0.82)],
    # sparse, syncopated: lets the bass and hats breathe
    "syncopated": [(0.0, 0.5, 1.0), (1.5, 0.5, 0.88), (2.75, 0.5, 0.9)],
    "pulse8": [(i * 0.5, 0.35, 1.0 if i % 2 == 0 else 0.8) for i in range(8)],
    # the chopped disco loop of filter house: short 16th-syncopated hits
    # that leave the kick's downbeats to the kick (pump it hard)
    "chop": [(0.0, 0.2, 1.0), (0.5, 0.2, 0.82), (0.75, 0.2, 0.9), (1.25, 0.2, 0.86),
             (1.75, 0.2, 0.92), (2.5, 0.2, 0.86), (3.0, 0.2, 0.96), (3.5, 0.2, 0.82),
             (3.75, 0.2, 0.88)],
    # big French house stabs: the one, the a of 1, the & of 2, then a held
    # push into the next bar
    "anthem": [(0.0, 0.3, 1.0), (0.75, 0.25, 0.86), (1.5, 0.3, 0.94),
               (2.5, 0.3, 0.9), (3.25, 0.7, 0.96)],
}


def chord_events(progression, rhythm="stabs", push=False, low=50, high=74,
                 rootless=True, velocity=90, gate=1.0, beats_per_bar=4.0,
                 start_beat=0.0, repeat_to_bars=None, max_notes=5,
                 transpose=0) -> List[dict]:
    """Notes for a progression laid out in a rhythm. Each chord fills its own
    span with the rhythm's hits that fall inside it (a two-chord bar plays
    the first half of the pattern on one and the second on the other).
    push: the first hit of each chord moves a 16th early, into the end of
    the chord before (the 'pushed' change house keys use). repeat_to_bars:
    loop the progression until that many bars are filled."""
    if rhythm not in CHORD_RHYTHMS:
        raise ValueError(f"unknown rhythm {rhythm!r}; one of {', '.join(CHORD_RHYTHMS)}")
    pattern = CHORD_RHYTHMS[rhythm]
    scale = beats_per_bar / 4.0
    span_total = max(s + l for _, s, l in progression)
    loops = 1
    if repeat_to_bars:
        need = repeat_to_bars * beats_per_bar
        loops = max(1, int(-(-need // span_total)))
    events, prev_voicing = [], None
    for k in range(loops):
        for idx, (ch, s, length) in enumerate(progression):
            base = k * span_total + s
            if repeat_to_bars and base >= repeat_to_bars * beats_per_bar - 1e-9:
                break
            v = voice(ch, prev_voicing, low, high, rootless, max_notes)
            prev_voicing = v
            bar_off = s % beats_per_bar
            hits = []
            for pb, pl, pv in pattern:
                b = pb * scale
                if bar_off - 1e-9 <= b < bar_off + length - 1e-9 or (
                        length >= beats_per_bar and b < beats_per_bar):
                    rel = b - bar_off if length < beats_per_bar else b
                    reps = int(length // beats_per_bar) if length >= beats_per_bar else 1
                    for r in range(max(1, reps)):
                        hits.append((rel + r * beats_per_bar, pl * scale, pv))
            if not hits:                      # chord shorter than any hit: hold it
                hits = [(0.0, length, 1.0)]
            for j, (rel, pl, pv) in enumerate(sorted(hits)):
                at = base + rel
                ln = min(pl, length - rel) * gate
                if push and j == 0 and at > 0.25 and rel == 0.0:
                    at -= 0.25
                    ln += 0.25
                for i, p in enumerate(v):
                    vel = int(round(velocity * pv)) - (3 if i == 0 else 0)
                    events.append({"pitch": p + transpose, "start_beat": round(start_beat + at, 4),
                                   "length_beats": round(max(0.05, ln), 4),
                                   "velocity": max(1, min(127, vel))})
    return events
