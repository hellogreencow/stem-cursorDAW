"""Basslines that lock to a four-on-the-floor kick.

A house bassline mostly stays off the kick: the kick owns the downbeats and
the sub energy there, so the bass speaks on the off-beats and the 16ths in
between, with short notes that leave room for the next kick. Movement comes
from octave jumps and chord tones (fifth, seventh) on the weaker 16ths, and
from answering bars that differ from the call. Each pattern here is a bar
of (beat, length, tone, velocity) where tone is a chord-tone role:

  R root   O octave above   L octave below   5 fifth   3 third   7 seventh

A fifth element "G" marks a glide: the note is held until just past the
next note's start (even into the next chord), so a mono synth in legato
mode with portamento slides into it, the 808 slide of moombahton, trap
and dancehall. ``glides`` in the result counts them.
"""
from typing import List, Tuple

# (beat, length, tone, velocity)
BASS_PATTERNS = {
    # rolling deep house line: off-beat roots, octave and fifth pickups
    "deep_house": [
        [(0.5, 0.35, "R", 108), (1.25, 0.2, "O", 78), (1.5, 0.35, "R", 100),
         (2.25, 0.2, "5", 76), (2.5, 0.35, "R", 104), (3.25, 0.2, "7", 80),
         (3.5, 0.4, "R", 98)],
        [(0.0, 0.3, "R", 96), (0.5, 0.35, "R", 106), (1.5, 0.3, "O", 92),
         (1.75, 0.2, "R", 72), (2.5, 0.35, "R", 104), (3.0, 0.2, "5", 74),
         (3.5, 0.25, "O", 90), (3.75, 0.2, "7", 76)],
    ],
    # the classic: a short root on every off-beat 8th
    "offbeat": [[(0.5, 0.35, "R", 105), (1.5, 0.35, "R", 98),
                 (2.5, 0.35, "R", 104), (3.5, 0.35, "R", 96)]],
    # 16ths between the kicks, octave bouncing
    "rolling": [[(b + s, 0.18, t, v) for b in range(4)
                 for s, t, v in ((0.25, "R", 86), (0.5, "O", 104), (0.75, "R", 80))]],
    # off-beat octaves, a garage/disco bounce
    "octave": [[(b + 0.5, 0.3, "O" if b % 2 else "R", 100) for b in range(4)]
               + [(b + 0.75, 0.2, "R" if b % 2 else "O", 74) for b in range(4)]],
    # afro house (2026-11-03): a round sub that rolls AROUND the four on the
    # floor, never on it (the kick owns the beat; the sidechain pump then has
    # nothing to fight), syncopated 16ths with an octave lift and a fifth;
    # call and answer bars. Deep and hypnotic: few notes, same register.
    "afro_roll": [
        [(0.5, 0.3, "R", 106), (1.25, 0.2, "R", 82), (1.75, 0.25, "O", 92),
         (2.5, 0.3, "R", 104), (3.25, 0.2, "5", 80), (3.75, 0.2, "R", 88)],
        [(0.75, 0.25, "R", 100), (1.5, 0.3, "R", 104), (2.25, 0.2, "5", 80),
         (2.75, 0.25, "R", 94), (3.5, 0.4, "O", 90)],
    ],
    # held sub roots, for breakdowns and intros
    "sub": [[(0.0, 3.9, "R", 96)]],
    # a French house riff: a mid-register line that plays ON the kick as well
    # as between, 16th syncopation, octave leaps and the minor third and
    # seventh; call and answer bars. Meant for a saw synth with a filter
    # envelope, driven into distortion (heavy, not polite); octave=1 or 2.
    "french_riff": [
        [(0.0, 0.22, "R", 118), (0.5, 0.2, "O", 104), (0.75, 0.2, "R", 86),
         (1.25, 0.2, "7", 98), (1.5, 0.4, "O", 112), (2.25, 0.2, "R", 90),
         (2.5, 0.2, "5", 100), (2.75, 0.2, "O", 94), (3.25, 0.2, "3", 96),
         (3.5, 0.45, "R", 112)],
        [(0.0, 0.22, "R", 118), (0.5, 0.2, "R", 96), (0.75, 0.2, "O", 106),
         (1.5, 0.2, "7", 100), (1.75, 0.2, "O", 92), (2.0, 0.3, "5", 108),
         (2.5, 0.2, "O", 100), (3.0, 0.2, "3", 94), (3.25, 0.2, "5", 98),
         (3.5, 0.2, "O", 110), (3.75, 0.2, "7", 96)],
    ],
    # 808 for moombahton / dancehall (100-110 bpm): a long root on the one,
    # the dembow's push notes, slides up to the octave and back, and a slide
    # into the next bar's root. Meant for a sine/808 voice in legato mode
    # with portamento (sounds.BASS_808); octave=1.
    "808_glide": [
        [(0.0, 1.3, "R", 116), (1.5, 0.4, "R", 100, "G"), (2.0, 0.85, "O", 108, "G"),
         (3.0, 0.4, "R", 102), (3.5, 0.4, "R", 98)],
        [(0.0, 0.65, "R", 116), (0.75, 0.6, "R", 100), (1.5, 0.4, "5", 102, "G"),
         (2.0, 1.3, "R", 110), (3.5, 0.45, "7", 98, "G")],
    ],
    # the same weight without slides: dembow-locked roots for verses
    "808_sub": [[(0.0, 1.3, "R", 114), (1.5, 0.4, "R", 98), (2.0, 1.3, "R", 110),
                 (3.5, 0.4, "R", 96)]],
    # straight 8th octaves, the disco / French touch pulse under a filtered loop
    "disco_octaves": [[(b * 0.5, 0.3, "R" if b % 2 == 0 else "O", 112 if b % 2 == 0 else 96)
                       for b in range(8)]],
}


def tone_offset(tone: str, chord) -> int:
    if tone == "R":
        return 0
    if tone == "O":
        return 12
    if tone == "L":
        return -12
    if tone == "5":
        return chord.tone("fifth")
    if tone == "3":
        return chord.tone("third")
    if tone == "7":
        return chord.tone("seventh")
    raise ValueError(tone)


def bass_events(progression, style="deep_house", octave=1, beats_per_bar=4.0,
                start_beat=0.0, repeat_to_bars=None, velocity_scale=1.0,
                transpose=0) -> List[dict]:
    """Notes for a progression (from chords.parse_progression). The root of
    each chord (or its slash bass) is placed in the 12 notes from G of
    ``octave`` up (octave 1: G1 to F#2, notes 31-42, the sub register a
    house bass lives in). Bars
    alternate between the style's call and answer bars."""
    if style not in BASS_PATTERNS:
        raise ValueError(f"unknown bass style {style!r}; one of {', '.join(BASS_PATTERNS)}")
    bars_pat = BASS_PATTERNS[style]
    scale = beats_per_bar / 4.0
    span_total = max(s + l for _, s, l in progression)
    loops = 1
    if repeat_to_bars:
        need = repeat_to_bars * beats_per_bar
        loops = max(1, int(-(-need // span_total)))
    out = []
    for k in range(loops):
        for ch, s, length in progression:
            base = k * span_total + s
            if repeat_to_bars and base >= repeat_to_bars * beats_per_bar - 1e-9:
                break
            root_pc = ch.bass if ch.bass is not None else ch.root
            # roots sit in one 12-note window starting on G of the octave
            # (octave 1: G1-F#2, 49-92 Hz), so a D does not drop to 37 Hz
            # while an A sits at 55: the line stays in one register
            low = (octave + 1) * 12 + 7
            root = low + (root_pc - low) % 12
            bar_no = int(round(base / beats_per_bar))
            pat = bars_pat[bar_no % len(bars_pat)]
            bar_off = s % beats_per_bar
            for step in pat:
                b, ln, tone, vel = step[:4]
                glide = len(step) > 4 and step[4] == "G"
                b *= scale
                if not (bar_off - 1e-9 <= b < bar_off + length - 1e-9):
                    continue
                at = base + (b - bar_off)
                end_limit = base + length
                ln = min(ln * scale, end_limit - at)
                p = root + tone_offset(tone, ch) + transpose
                ev = {"pitch": p, "start_beat": round(start_beat + at, 4),
                      "length_beats": round(max(0.05, ln), 4),
                      "velocity": max(1, min(127, int(round(vel * velocity_scale))))}
                if glide:
                    ev["glide"] = True
                out.append(ev)
    out.sort(key=lambda e: e["start_beat"])
    for i, ev in enumerate(out):
        if not ev.pop("glide", False):
            continue
        nxt = next((e for e in out[i + 1:] if e["start_beat"] > ev["start_beat"] + 1e-9), None)
        if nxt is None:
            continue          # the line's last note: nothing to slide into
        if nxt["pitch"] == ev["pitch"]:
            continue          # same note: nothing to slide, and no overlap
        # held just past the next note's start: legato + portamento slides
        ev["length_beats"] = round(nxt["start_beat"] - ev["start_beat"] + GLIDE_OVERLAP, 4)
        ev["glides_to"] = nxt["pitch"]
    return out


#: beats a glide note overlaps the note it slides into
GLIDE_OVERLAP = 0.06
