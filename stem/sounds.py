"""What Stem knows about how installed instruments actually sound.

Two kinds of knowledge, both measured from Ardour exports (2026-10-20,
stock Ardour 9.8 on Debian; method: one written note per sound, the
exported audio's fundamental found by harmonic product spectrum):

* SOUNDING_OFFSETS: presets that sound at another octave than the written
  note. MDA JX10's bass presets sound two octaves down, DX10's upright
  basses one, setBfree's default registration (16' drawbar) one. A bassline
  written at A1 on JX10 "Analog Bass" comes out at 27 Hz, below most
  speakers. Stem's generators (insert_bassline, insert_chords) write those
  presets higher by the offset so they SOUND where the music is meant to
  be, and say so; get_midi_notes then shows the written (shifted) notes.
* ROLE_PICKS: for each role a groove needs, the installed sounds to try,
  best first, with why. get_style_guide and list_instruments use them.
"""
from typing import Optional

ZYN = "http://zynaddsubfx.sourceforge.net"
JX10 = "http://drobilla.net/plugins/mda/JX10"
DX10 = "http://drobilla.net/plugins/mda/DX10"
EPIANO = "http://drobilla.net/plugins/mda/EPiano"
BFREE = "http://gareus.org/oss/lv2/b_synth"
CALF_MONO = "http://calf.sourceforge.net/plugins/Monosynth"
CALF_ORGAN = "http://calf.sourceforge.net/plugins/Organ"
SYNTHV1 = "http://synthv1.sourceforge.net/lv2"
DRUMKV1 = "http://drumkv1.sourceforge.net/lv2"
REASONABLE = "https://community.ardour.org/node/7596"

# (instrument id, preset or None for "any / default") -> semitones heard
# relative to written
SOUNDING_OFFSETS = {
    (JX10, "Analog Bass"): -24,
    (JX10, "Analog Bass 2"): -24,
    (JX10, "Fretless Bass"): -24,      # 2026-10-19 run (68c5df64)
    (JX10, "Soft Pick Bass"): -24,     # 2026-10-19 run
    (DX10, "Upright Bass 1"): -12,     # 2026-10-19 run
    (DX10, "Upright Bass 2"): -12,     # 2026-10-19 run
    (DX10, "Sine Bass"): -24,
    (ZYN, "olivers-other: 0036-Soft Saw Bass.xiz"): -24,
    (ZYN, "olivers-100: 0058-Basic Thick Bass.xiz"): -12,
    (CALF_MONO, "Fat Bass"): 12,
    (BFREE, None): -12,                # default registration: 16' drawbar out
    (CALF_ORGAN, "Std Jimmy"): -12,
    (SYNTHV1, None): -24,
}

# role -> [(instrument id, preset or None, why)], best first
ROLE_PICKS = {
    "house_drums": [
        (DRUMKV1, "Stem Deep House Kit", "electronic kit: round 56 Hz kick, thick clap, "
                                        "soft hats, shaker, congas (python -m stem.kits install)"),
        (DRUMKV1, "Stem Classic House Kit", "punchier electronic kit"),
        ("http://gareus.org/oss/lv2/avldrums#BlackPearl", None,
         "acoustic kit: plays the groove, but sounds like a drummer, not a drum machine"),
    ],
    "bass": [
        (ZYN, "Bass: 0003-Bass 3 _analog_.xiz", "warm analog bass at the written octave, "
                                               "most energy under 120 Hz with a soft mid bite"),
        (CALF_MONO, "Kill Dat Sub", "pure sub (84% of its energy under 120 Hz): layer or "
                                    "for very deep lines"),
        (ZYN, "Companion: 0054-Sub Phase Bass.xiz", "deep sub with movement"),
        (JX10, "Analog Bass", "classic, but sounds 2 octaves under the written note "
                              "(Stem compensates)"),
        (REASONABLE, None, "Ardour's built-in synth: thin, a last resort"),
    ],
    "keys": [
        (EPIANO, "Default", "warm Rhodes-style electric piano, the deep house chord sound"),
        (ZYN, "Rhodes: 0041-Soft Rhodes.xiz", "softer, rounder electric piano"),
        (ZYN, "Rhodes: 0033-FM Rhodes 1.xiz", "brighter FM piano that sustains"),
    ],
    "organ": [
        (BFREE, None, "tonewheel organ (Hammond-style) for house organ stabs; its default "
                      "registration sounds an octave under the written note (Stem compensates)"),
        (ZYN, "Organ: 0065-Nice Organ 1.xiz", "brighter, M1-style organ"),
        (CALF_ORGAN, "Std Jimmy", "drawbar organ"),
    ],
    "pad": [
        (ZYN, "olivers-other: 0012-Warm Pad.xiz", "slow, warm swell (+13 dB over two "
                                                  "beats) for breakdowns"),
        (ZYN, "Pads: 0003-Analog Pad 1.xiz", "brighter analog pad"),
    ],
    "fx": [
        (ZYN, "Noises: 0006-Wind.xiz", "swelling noise: put a filter sweep on it for a riser"),
    ],
    # French house roles (2026-10-20, measured from Ardour 9.8 exports of one
    # 4-bar stab pattern per candidate: band energy, decay, L/R correlation)
    "french_kit": [
        (DRUMKV1, "Stem French House Kit", "loud 56 Hz kick with a mid punch, big clap, tight "
                                          "roll snare, electronic crash, reverse crash, impact"),
        (DRUMKV1, "Stem Classic House Kit", "punchy house kit"),
    ],
    "saw_bass": [
        (CALF_MONO, None, "mono saw synth with a filter envelope: set Osc1/Osc2 Sawtooth, "
                          "24 dB low-pass, high resonance, short decay (FRENCH_BASS), then "
                          "add_drive heavy + distort for the gritty riff"),
        (ZYN, "Bass: 0003-Bass 3 _analog_.xiz", "softer analog bass if Calf is missing"),
    ],
    "saw_stabs": [
        (ZYN, "Collection: 0034-Hard Saw.xiz", "thick, wide detuned saw (L/R 0.52) that "
                                               "sustains: chopped chords, filter house loop"),
        (ZYN, "Brass: 0066-Fat Brass.xiz", "brightest (air above 10 kHz), snappy 65 ms "
                                           "decay: punchy stabs"),
        (ZYN, "Collection: 0014-Super Square.xiz", "loudest, thick square stack"),
    ],
    "robot_lead": [
        (ZYN, "Collection: 0035-Voiced Saw.xiz", "a saw through a formant (vowel) filter, energy "
                                                 "at 1-5 kHz and nothing above: the robot/talkbox "
                                                 "colour; it is very wide, fold it to mono"),
    ],
    "vocoder_carrier": [
        (CALF_MONO, None, "two bright saws, filter open, full sustain (VOCODER_CARRIER): "
                          "the harmonics a vocoder needs to form words"),
        (ZYN, "Collection: 0034-Hard Saw.xiz", "thick detuned saw stack if Calf is missing"),
    ],
    # moombahton / Major Lazer roles (2026-10-23)
    "moombah_kit": [
        (DRUMKV1, "Stem Moombahton Kit", "punchy kick, tight dembow snare, big clap, tuned "
                                        "boomy toms, synthesized air horn on 58 (long) / 59 "
                                        "(short)"),
        (DRUMKV1, "Stem Classic House Kit", "house kit: no toms or horn"),
    ],
    "808": [
        (CALF_MONO, None, "sine 808 with a touch of triangle an octave up (so it reads on "
                          "small speakers), long decay, fingered legato + portamento so "
                          "overlapping notes slide (BASS_808); add_drive warm for grit"),
        (ZYN, "Companion: 0054-Sub Phase Bass.xiz", "deep sub, no slides"),
    ],
    # afro house roles (2026-11-03)
    "afro_kit": [
        (DRUMKV1, "Stem Afro House Kit", "tight electronic kick under real djembes (congas, "
                                        "bongos), dunun drums as toms and dunun bells on "
                                        "67/68 (python -m stem.kits install)"),
        (DRUMKV1, "Stem Deep House Kit", "electronic house kit: congas and bongos, no toms"),
    ],
    "mallet": [
        (DX10, "Log Drum", "FM log drum / marimba: a short, woody, pitched knock, the "
                           "afro house hook sound"),
        (DX10, "Tinkle", "brighter FM bell-mallet, kalimba-like"),
        (DX10, "Koto", "plucked FM koto"),
        (EPIANO, "Default", "electric piano if DX10 is missing"),
    ],
    "pluck_lead": [
        (CALF_MONO, None, "bright saw + square pluck with a snappy filter envelope "
                          "(PLUCK_LEAD) for the short catchy drop motif; widen it with a "
                          "delay or chorus"),
        (ZYN, "Collection: 0034-Hard Saw.xiz", "thicker detuned saw if Calf is missing"),
    ],
    "pitch_riser": [
        (CALF_MONO, None, "saw that glides (add_riser sets legato + portamento)"),
    ],
}

#: Calf Monosynth set up as a French house riff bass: two saws an octave
#: apart (the lower one for weight), 24 dB low-pass with resonance, a fast
#: filter envelope for the bite, a little glide only between legato notes.
#: Parameter names as Calf reports them; set each with set_plugin_parameter
#: on plugin 0.
FRENCH_BASS = {
    "Osc1 Wave": 0, "Osc2 Wave": 0, "Osc2 Transpose": -12, "O1<>2 Detune": 12,
    "O1<>2 Mix": 0.45, "Filter": 1, "Cutoff": 420, "Resonance": 3.2,
    "Env->Cutoff": 5200, "Env->Res": 0.3, "EG1 Attack": 1, "EG1 Decay": 190,
    "EG1 Sustain": 0.18, "EG1 Release": 60, "Vel->Filter": 0.6, "Vel->Amp": 0.4,
    "Legato Mode": 0, "Portamento": 1, "Volume": 0.6,
    "EG2 Attack": 1, "EG2 Decay": 300, "EG2 Sustain": 0.8, "Release": 50,
    "LFO1->Pitch": 0,
}


#: Calf Monosynth as a vocoder carrier: a vocoder can only shape harmonics
#: the carrier has, so two saws slightly detuned, the low-pass wide open, no
#: filter envelope, full sustain, a short glide between legato notes for the
#: robotic slur. Set with set_plugin_parameter on plugin 0 like FRENCH_BASS.
VOCODER_CARRIER = {
    "Osc1 Wave": 0, "Osc2 Wave": 0, "Osc2 Transpose": 0, "O1<>2 Detune": 9,
    "O1<>2 Mix": 0.5, "Filter": 0, "Cutoff": 12000, "Resonance": 0.7,
    "Env->Cutoff": 0, "Env->Res": 0, "EG1 Attack": 1, "EG1 Decay": 100,
    "EG1 Sustain": 1.0, "EG1 Release": 60, "Vel->Filter": 0, "Vel->Amp": 0.2,
    "Legato Mode": 0, "Portamento": 30, "Volume": 0.5,
    "EG2 Attack": 2, "EG2 Decay": 100, "EG2 Sustain": 1.0, "Release": 60,
    "LFO1->Pitch": 0,
}


#: Calf Monosynth as an 808: a sine with a little triangle an octave up
#: (harmonics so the line reads on phones and laptops), filter open, long
#: decay with some sustain, and fingered legato with a short portamento:
#: only notes that overlap the next one slide into it (insert_bassline
#: style 808_glide writes those overlaps). Measured live (9.8, 2026-10-23):
#: the slides take about 0.1 s; at Volume 0.35 the 808 alone sits ~1 LU
#: under the moombahton kit, at 0.7 it was 8 LU over it. Set with set_plugin_parameter
#: on plugin 0 like FRENCH_BASS.
BASS_808 = {
    "Osc1 Wave": 3, "Osc2 Wave": 4, "Osc2 Transpose": 12, "O1<>2 Detune": 0,
    "O1<>2 Mix": 0.2, "Filter": 0, "Cutoff": 1800, "Resonance": 0.7,
    "Env->Cutoff": 0, "Env->Res": 0, "Env->Amp": 1, "EG2->Amp": 0,
    "EG1 Attack": 1, "EG1 Decay": 1500, "EG1 Sustain": 0.45, "EG1 Release": 90,
    "Key Follow": 0, "Vel->Filter": 0, "Vel->Amp": 0.25,
    "Legato Mode": 3, "Portamento": 110, "Volume": 0.35, "LFO1->Pitch": 0,
}

#: Calf Monosynth as a pluck lead: saw plus a square an octave up, a
#: resonant 24 dB low-pass snapped open by a fast filter envelope, no
#: sustain, so each note is a short bright pluck that leaves space.
PLUCK_LEAD = {
    "Osc1 Wave": 0, "Osc2 Wave": 1, "Osc2 Transpose": 12, "O1<>2 Detune": 14,
    "O1<>2 Mix": 0.4, "Filter": 1, "Cutoff": 700, "Resonance": 2.2,
    "Env->Cutoff": 6500, "Env->Res": 0, "Env->Amp": 1, "EG2->Amp": 0,
    "EG1 Attack": 1, "EG1 Decay": 210, "EG1 Sustain": 0.0, "EG1 Release": 140,
    "Vel->Filter": 0.5, "Vel->Amp": 0.3, "Legato Mode": 0, "Portamento": 1,
    "Volume": 0.5, "LFO1->Pitch": 0,
}


def sounding_offset(instrument_id: Optional[str], preset: Optional[str]) -> int:
    if not instrument_id:
        return 0
    if (instrument_id, preset) in SOUNDING_OFFSETS:
        return SOUNDING_OFFSETS[(instrument_id, preset)]
    if not preset and (instrument_id, None) in SOUNDING_OFFSETS:
        return SOUNDING_OFFSETS[(instrument_id, None)]
    if (instrument_id, None) in SOUNDING_OFFSETS and preset in (None, "", "Default"):
        return SOUNDING_OFFSETS[(instrument_id, None)]
    return 0


def track_instrument(ctx, track_id):
    """(instrument id, preset) of a track's first instrument plugin, from the
    session overview; (None, None) when unknown."""
    try:
        overview = ctx.bridge.get_session_overview()
    except Exception:
        return None, None
    t = next((t for t in overview.tracks if t.track_id == track_id), None)
    if t is None:
        return None, None
    plugins = [p for p in getattr(t, "plugins", None) or [] if isinstance(p, dict)]
    for p in plugins:
        if p.get("instrument") is True:
            return p.get("id"), p.get("preset") or None
    for p in plugins:
        if p.get("instrument") is not False and not p.get("effect"):
            return p.get("id"), p.get("preset") or None
    return None, None


def compensation(ctx, track_id) -> dict:
    """How far to shift written notes so they sound as meant, and why."""
    iid, preset = track_instrument(ctx, track_id)
    off = sounding_offset(iid, preset)
    if not off:
        return {"semitones": 0}
    what = f"{preset} ({iid})" if preset else iid
    word = "under" if off < 0 else "over"
    n = abs(off) // 12
    return {"semitones": -off,
            "note": f"{what} sounds {n} octave{'s' if n > 1 else ''} {word} the written "
                    f"note (measured from Ardour exports), so the notes were written "
                    f"{n} octave{'s' if n > 1 else ''} {'up' if off < 0 else 'down'} to "
                    "sound in the intended register"}


def annotate(entry: dict) -> dict:
    """Add measured knowledge to a list_instruments entry."""
    offs = {p: o for (i, p), o in SOUNDING_OFFSETS.items() if i == entry.get("id")}
    if offs:
        entry["sounding_octaves"] = {("(default)" if p is None else p): o // 12
                                     for p, o in offs.items()}
    good = []
    for role, picks in ROLE_PICKS.items():
        for iid, preset, why in picks:
            if iid == entry.get("id"):
                good.append({"role": role, "preset": preset, "why": why})
    if good:
        entry["good_for"] = good
    return entry


#: Parameter settings Stem applies on top of a preset it picks, by
#: (instrument id, preset). MDA ePiano "Default" is warm but has almost
#: nothing above 2 kHz (LIVE_ARDOUR.md, deep house). Measured 2026-10-21 on
#: 9.8 from an exported Am9 stab (A3-B4): Treble Boost 1.0 and Hardness 0.75
#: lift the 2-5 kHz band from -22.5 to -17.2 dB under the total and 5-12 kHz
#: from -38.4 to -32.7, same pitch, same Rhodes. (zyn's Rhodes presets are
#: brighter still, -10 to -13 dB, but sustain like an FM piano: a different
#: instrument, so they stay alternatives.)
PRESET_SETUPS = {
    (EPIANO, "Default"): {"Treble Boost": 1.0, "Hardness": 0.75},
}
