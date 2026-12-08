"""Sampled electronic drum kits for drumkv1, built from Hydrogen's drum kits.

Stock Ardour has no electronic kit: AVL Drumkits are acoustic (jazz and rock
kits), and a house or techno groove on them sounds like a drummer playing a
disco beat. Debian and Ubuntu ship good electronic samples in
``hydrogen-drumkits`` (GPL), and the ``drumkv1-lv2`` sampler plays any sample
on any note, but drumkv1 is silent until samples are loaded in its window.

``python -m stem.kits install`` writes LV2 presets for drumkv1 that map those
samples to General MIDI drum notes (36 kick, 39 clap, 42/46 hats, 82 shaker,
congas, bongos...). Ardour lists LV2 presets at start-up, so after the next
Ardour start ``list_instruments`` shows drumkv1 with presets such as
"Stem Deep House Kit", and ``create_midi_track`` loads one by name. Every
Stem drum pattern then plays on it unchanged.

Nothing is copied: the presets point at the samples where the package put
them. A kit is only written when every sample it needs is found.
"""
import argparse
import base64
import os
import sys
from xml.sax.saxutils import escape

DRUMKV1_URI = "http://drumkv1.sourceforge.net/lv2"
BUNDLE = "stem-kits.lv2"
KIT_PREFIX = "Stem "

HYDROGEN_DIRS = (
    "/usr/share/hydrogen/data/drumkits",
    "/usr/local/share/hydrogen/data/drumkits",
    "~/.hydrogen/data/drumkits",
    "~/.local/share/hydrogen/data/drumkits",
)

EE = "ElectricEmpireKit"
#: samples Stem synthesizes itself (stem/kits.py synth_fx), written into the
#: bundle's samples/ folder at install: an electronic noise crash, the same
#: crash reversed (a swell that peaks on the one) and a sub-drop impact.
#: Hydrogen's free kits have no electronic crash; the only crashes are
#: acoustic cymbals, which sound wrong in a house or French house kit.
SYNTH = "stem-synth"
HE = "HardElectro1"
GH = "Gimme A Hand 1.0"
BP = "The Black Pearl 1.0"

# note: (kit, file, {param: value}). GEN1_GROUP puts the hats in one choke
# group, so a closed hat cuts the open one as on a drum machine.
# DCA1_VOLUME / OUT1_VOLUME are drumkv1's own 0..1 levels (0.5 = unity).
HAT = {"GEN1_GROUP": 1}
_PERC = {
    37: (GH, "Clave-Med.wav", {}),            # side stick / rim click
    54: (GH, "Tambourine-Med.wav", {}),
    56: (GH, "Cowbell-Med.wav", {}),
    60: (GH, "BongoHi-Med.wav", {}),
    61: (GH, "BongoLo-Med.wav", {}),
    62: (EE, "EE_Conga_1.flac", {"GEN1_COARSE": 0.55}),   # mute hi conga, a tone up
    63: (EE, "EE_Conga_1.flac", {}),          # open hi conga
    64: (EE, "EE_Conga_2.flac", {}),          # low conga
    69: (GH, "Maraca-Soft.wav", {}),          # cabasa
    70: (GH, "Maraca-Soft.wav", {}),          # maracas
    75: (GH, "Clave-Soft.wav", {}),
    82: (GH, "Maraca-Med.wav", {}),           # shaker
    49: (SYNTH, "stem_noise_crash.wav", {}),   # electronic crash (synthesized)
    55: (SYNTH, "stem_reverse_crash.wav", {}), # reverse crash: start it 4 beats early
    57: (SYNTH, "stem_impact.wav", {}),        # sub-drop impact for the one
    51: (BP, None, {}),                       # ride, looked up by name
}

KITS = {
    "Stem Deep House Kit": {
        "about": "deep, round electronic kick (56 Hz body), thick clap, soft "
                 "closed and open hats, shaker, congas and bongos",
        "notes": {
            36: (EE, "EE_Kick_Hard_1.flac", {}),
            35: (EE, "EE_Kick_Low_2.flac", {}),
            38: (HE, "PowR_SN_1.flac", {}),
            39: (HE, "Amp_Clap_1.flac", {}),
            40: (EE, "EE_Clap.flac", {}),
            42: (HE, "FX_Chh_01.flac", HAT),
            44: (HE, "Hard_CHH_02.flac", HAT),
            46: (HE, "Hard_Hse_OHH_1.flac", HAT),
            **_PERC,
        },
    },
    "Stem Classic House Kit": {
        "about": "punchier house kick, tight clap, bright hats, same percussion",
        "notes": {
            36: (HE, "HardHse_K_02.flac", {}),
            35: (EE, "EE_Kick_Lite_1.flac", {}),
            38: (EE, "EE_Snare_Ring.flac", {}),
            39: (HE, "Clap_1.flac", {}),
            40: (EE, "EE_Clap_Hard.flac", {}),
            42: (HE, "CHH_1.flac", HAT),
            44: (HE, "Hard_CHH_01.flac", HAT),
            46: (EE, "EE_Hat_Op_Dirty.flac", HAT),
            **_PERC,
        },
    },
    "Stem French House Kit": {
        "about": "heavy French house kit: loud 56 Hz kick with a mid punch, big wide "
                 "clap, tight snare for rolls, bright closed hats, electronic crash, "
                 "reverse crash and impact",
        "notes": {
            36: (HE, "HardHse_K_02.flac", {}),
            35: (EE, "EE_Kick_Power.flac", {}),
            38: (EE, "EE_Snare_3.flac", {}),
            39: (HE, "Amp_Clap_1.flac", {}),
            40: (EE, "EE_Clap_Hard.flac", {}),
            42: (HE, "CHH_1.flac", HAT),
            44: (HE, "PowR_HH_1.flac", HAT),
            46: (HE, "Hard_Hse_OHH_1.flac", HAT),
            **_PERC,
        },
    },
}

KITS["Stem Moombahton Kit"] = {
    "about": "moombahton / dancehall kit: punchy kick, tight dembow snare, big clap, "
             "tuned boomy toms and a synthesized air horn (long on 58, short on 59), "
             "shaker, rim, congas, electronic crash and impact",
    "notes": {
        36: (HE, "HardHse_K_02.flac", {}),
        35: (EE, "EE_Kick_Power.flac", {}),
        38: (EE, "EE_Snare_3.flac", {}),
        39: (HE, "Amp_Clap_1.flac", {}),
        40: (HE, "Clap_1.flac", {}),
        42: (HE, "CHH_1.flac", HAT),
        44: (HE, "PowR_HH_1.flac", HAT),
        46: (HE, "Hard_Hse_OHH_1.flac", HAT),
        **_PERC,
        41: (SYNTH, "stem_tom_41.wav", {}),
        45: (SYNTH, "stem_tom_45.wav", {}),
        47: (SYNTH, "stem_tom_47.wav", {}),
        50: (SYNTH, "stem_tom_50.wav", {}),
        58: (SYNTH, "stem_air_horn.wav", {}),
        59: (SYNTH, "stem_air_horn_short.wav", {}),
    },
}

#: The hit's kit (2026-11-04): every drum synthesized by Stem itself
#: (stem/drumsynth.py) for a modern house drop: a tuned kick with a real
#: transient (click 28 dB more top in its first 15 ms than EE_Kick_Hard_1,
#: attack 1.0 vs 2.3 ms, 4.5 dB more RMS at the same peak), a three-hand clap
#: with a room tail, 808-style hats. Percussion as in the other kits.
KITS["Stem Punch House Kit"] = {
    "about": "modern house drop kit, synthesized by Stem: punchy tuned kick (Ab1) with a "
             "click, layered clap with a room tail, crisp 808-style hats, snare for rolls",
    "notes": {
        **_PERC,
        36: (SYNTH, "stem_punch_kick.wav", {}),
        35: (SYNTH, "stem_punch_kick_low.wav", {}),
        38: (SYNTH, "stem_punch_snare.wav", {}),
        39: (SYNTH, "stem_punch_clap.wav", {}),
        40: (SYNTH, "stem_punch_clap_wide.wav", {}),
        42: (SYNTH, "stem_punch_hat.wav", HAT),
        44: (SYNTH, "stem_punch_hat_soft.wav", HAT),
        46: (SYNTH, "stem_punch_hat_open.wav", HAT),
    },
}

#: The dark drop's kit (2026-11-07, stem/dark.py): the Punch House Kit's
#: design made heavier and darker for a deep house drop: a kick tuned to A1
#: (55 Hz) with a longer body (decay 0.22 s), half the click and a third of
#: the 1.1 kHz knock, a clap centred at 0.9 kHz with a longer tail and room, a snare at 165 Hz for
#: the build rolls, a softer closed hat.
KITS["Stem Deep Dark Kit"] = {
    "about": "dark deep house kit, synthesized by Stem: heavy kick tuned to A1, dark roomy "
             "clap, low snare for rolls, soft hats",
    "notes": {
        **_PERC,
        36: (SYNTH, "stem_dark_kick.wav", {}),
        35: (SYNTH, "stem_punch_kick_low.wav", {}),
        38: (SYNTH, "stem_dark_snare.wav", {}),
        39: (SYNTH, "stem_dark_clap.wav", {}),
        40: (SYNTH, "stem_punch_clap_wide.wav", {}),
        42: (SYNTH, "stem_dark_hat.wav", HAT),
        44: (SYNTH, "stem_punch_hat_soft.wav", HAT),
        46: (SYNTH, "stem_punch_hat_open.wav", HAT),
    },
}

#: The warm palette's kit (2026-11-10, stem/deep.py): the Deep Dark Kit with
#: an untuned kick. The dark kick (A1, ~470 ms ring) held an A under the warm
#: song's F, D and E bars; stem_deep_kick is centred on 52 Hz but rings ~205
#: ms (drumsynth.tonal_ring), a thump rather than a note.
KITS["Stem Deep Round Kit"] = {
    "about": "warm deep house kit, synthesized by Stem: short round kick with no held pitch, "
             "dark roomy clap, low snare for rolls, soft hats",
    "notes": {**KITS["Stem Deep Dark Kit"]["notes"], 36: (SYNTH, "stem_deep_kick.wav", {})},
}

#: Afro house (2026-11-03): the hand drums are Hydrogen's "circAfrique v4"
#: kit (GPL, real West African djembes and the three dunun drums, recorded
#: dry): djembe tone / slap / bass on the conga notes, a second djembe on the
#: bongos, the dunun heads as the toms (kenkeni high, sangban mid, dununba
#: floor) and the dunun bells on the agogo notes and the cowbell. Kick, clap
#: and hats stay electronic and tight (the Deep House Kit's), shaker and rim
#: click from Gimme A Hand.
CA = "circAfrique v4"
KITS["Stem Afro House Kit"] = {
    "about": "afro house kit: tight round electronic kick, soft clap and hats, real djembes "
             "on the congas and bongos, dunun drums as toms, dunun bells on the agogo "
             "notes (67/68), shaker and rim click",
    "notes": {
        **_PERC,
        36: (EE, "EE_Kick_Hard_1.flac", {}),
        35: (EE, "EE_Kick_Low_2.flac", {}),
        38: (HE, "PowR_SN_1.flac", {}),
        39: (EE, "EE_Clap.flac", {}),
        40: (HE, "Amp_Clap_1.flac", {}),
        42: (HE, "FX_Chh_01.flac", HAT),
        44: (HE, "Hard_CHH_02.flac", HAT),
        46: (HE, "Hard_Hse_OHH_1.flac", HAT),
        60: (CA, "Djembe1 Slap.wav", {}),       # bongo hi: a second djembe's slap
        61: (CA, "Djembe1 Tone.wav", {}),       # bongo lo: its open tone
        62: (CA, "Djembe2 Slap.wav", {}),       # mute / slap conga
        63: (CA, "Djembe2 Tone.wav", {}),       # open conga: djembe tone
        64: (CA, "Djembe2 Bass.wav", {}),       # low conga: djembe bass
        41: (CA, "Dununba1 Head Hit.wav", {}),  # floor tom: dununba (lowest dunun)
        45: (CA, "Sangban1 Head Hit.wav", {}),  # low tom: sangban
        47: (CA, "Kenkeni1 Head Hit.wav", {}),  # mid tom: kenkeni
        50: (CA, "Kenkeni1 Head Mute.wav", {}), # high tom: kenkeni muted
        56: (CA, "Kenkeni1 Bell Hit.wav", {}),  # cowbell: kenkeni bell
        67: (CA, "Sangban1 Bell Hit.wav", {}),  # high agogo: sangban bell
        68: (CA, "Dununba1 Bell.wav", {}),      # low agogo: dununba bell
    },
}

_BY_NAME = {49: ("crash",), 51: ("ride",)}


def hydrogen_dirs(extra=None):
    """Hydrogen drumkit folders that exist: ``extra`` (e.g. ``--hydrogen-dir``)
    first, then ``STEM_HYDROGEN_DIRS`` (``os.pathsep``-separated), then the
    standard places. A kit set that lives somewhere else (a chroot, a custom
    prefix, a copied folder) is reachable without symlinks."""
    env = [p for p in os.environ.get("STEM_HYDROGEN_DIRS", "").split(os.pathsep) if p]
    out = []
    for d in (os.path.expanduser(p) for p in list(extra or []) + env + list(HYDROGEN_DIRS)):
        if os.path.isdir(d) and d not in out:
            out.append(d)
    return out


def _find(kit, filename, note, roots, synth_dir=None):
    if kit == SYNTH:
        if not synth_dir:
            return None
        p = os.path.join(synth_dir, filename)
        return p if os.path.isfile(p) else None
    for root in roots:
        d = os.path.join(root, kit)
        if not os.path.isdir(d):
            continue
        if filename:
            p = os.path.join(d, filename)
            if os.path.isfile(p):
                return p
            continue
        words = _BY_NAME.get(note, ())
        for f in sorted(os.listdir(d)):
            low = f.lower()
            if any(w in low for w in words) and low.endswith((".wav", ".flac")):
                return os.path.join(d, f)
    return None


def kit_samples(name, roots=None, synth_dir=None):
    """{note: (path, params)} for a kit, or raise LookupError naming what is
    missing. Optional notes (ride, and the synthesized FX when synth_dir is
    not given) are dropped when not found."""
    roots = roots if roots is not None else hydrogen_dirs()
    out, missing = {}, []
    for note, (kit, filename, params) in sorted(KITS[name]["notes"].items()):
        p = _find(kit, filename, note, roots, synth_dir)
        if p:
            out[note] = (p, params)
        elif filename and kit != SYNTH:
            missing.append(f"{kit}/{filename}")
    if missing:
        raise LookupError("missing samples: " + ", ".join(missing))
    return out


# ---------------------------------------------------------------- synth FX

def _write_wav(path, samples, sr=48000):
    """16-bit mono WAV, peak-normalized to -3 dBFS."""
    import struct
    import wave
    peak = max(1e-9, max(abs(v) for v in samples))
    g = 0.708 / peak
    data = struct.pack("<%dh" % len(samples),
                       *(int(max(-32767, min(32767, v * g * 32767))) for v in samples))
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(data)


def _noise_crash(sr=48000, seconds=2.2, seed=49):
    """An electronic crash: high-passed noise with six detuned square
    partials (the metallic ring of a 909-style crash), a fast burst and a
    0.55 s exponential tail."""
    import math
    import random
    rng = random.Random(seed)
    n = int(sr * seconds)
    out, hp1, hp2, x1, x2 = [], 0.0, 0.0, 0.0, 0.0
    a = math.exp(-2 * math.pi * 4500 / sr)          # one-pole high-pass at ~4.5 kHz
    partials = (3312.0, 4187.0, 5066.0, 6123.0, 7388.0, 8710.0)
    for i in range(n):
        t = i / sr
        x = rng.uniform(-1, 1)
        hp1 = a * (hp1 + x - x1)
        x1 = x
        hp2 = a * (hp2 + hp1 - x2)
        x2 = hp1
        ring = sum(1.0 if math.sin(2 * math.pi * f * t) >= 0 else -1.0 for f in partials) / 6
        env = math.exp(-t / 0.55) * (1 - math.exp(-t / 0.002))
        burst = math.exp(-t / 0.04)
        out.append(env * (0.8 * hp2 + 0.22 * ring * (0.35 + 0.65 * burst)))
    return out


def _impact(sr=48000, seconds=2.4, seed=57):
    """A sub-drop impact: a sine falling from 110 Hz to 38 Hz with a 0.8 s
    tail, a short low-passed noise thump on top, soft-clipped."""
    import math
    import random
    rng = random.Random(seed)
    n = int(sr * seconds)
    out, ph, lp = [], 0.0, 0.0
    b = 1 - math.exp(-2 * math.pi * 2500 / sr)
    for i in range(n):
        t = i / sr
        f = 38 + 72 * math.exp(-t / 0.18)
        ph += 2 * math.pi * f / sr
        sub = math.sin(ph) * math.exp(-t / 0.8) * (1 - math.exp(-t / 0.003))
        lp += b * (rng.uniform(-1, 1) - lp)
        thump = lp * math.exp(-t / 0.09) * 1.6
        out.append(math.tanh(1.8 * (sub + thump)))
    return out


def _tom(f_end, sr=48000, seconds=0.9, seed=41):
    """A tuned electronic tom (the boomy, pitched toms of moombahton and
    dancehall fills): a sine dropping from 2.3x to its pitch in ~35 ms,
    a 0.3 s decay, a 4 ms noise click, softly saturated, faded out over
    the last 80 ms so the sample ends without a click."""
    import math
    import random
    rng = random.Random(seed)
    n = int(sr * seconds)
    out, ph = [], 0.0
    for i in range(n):
        t = i / sr
        f = f_end * (1 + 1.3 * math.exp(-t / 0.035))
        ph += 2 * math.pi * f / sr
        body = math.sin(ph) * math.exp(-t / 0.3) * (1 - math.exp(-t / 0.0015))
        click = rng.uniform(-1, 1) * math.exp(-t / 0.004) * 0.35
        fade = min(1.0, (seconds - t) / 0.08)
        out.append(math.tanh(1.5 * (body + click)) * 0.9 * fade)
    return out


def _air_horn(seconds, sr=48000, f0=466.16):
    """A dancehall air horn stab, synthesized (no sample): three detuned
    saw-like tones that scoop up into pitch, a rough 28 Hz flutter, driven
    hard, with a brassy resonance near 1.6 kHz; fast attack, short release."""
    import math
    import numpy as np
    n = int(sr * seconds)
    t = np.arange(n) / sr
    y = np.zeros(n)
    for det, g in ((1.0, 1.0), (1.0045, 0.8), (0.9958, 0.8), (0.5, 0.35)):
        f = f0 * det * (1 - 0.07 * np.exp(-t / 0.025))
        ph = np.cumsum(2 * math.pi * f / sr)
        for h in range(1, 26):
            if h * f0 * det > 0.45 * sr:
                break
            y += g * np.sin(h * ph) / h
    y *= 1 + 0.18 * np.sin(2 * math.pi * 28 * t)
    # brassy resonance: a two-pole band-pass around 1.6 kHz mixed in
    r, w = 0.985, 2 * math.pi * 1600 / sr
    a1, a2 = -2 * r * math.cos(w), r * r
    bp = np.zeros(n)
    y1 = y2 = 0.0
    for i in range(n):
        v = (1 - r) * y[i] - a1 * y1 - a2 * y2
        bp[i] = v
        y2, y1 = y1, v
    y = y / (np.max(np.abs(y)) + 1e-9) + 2.5 * bp / (np.max(np.abs(bp)) + 1e-9)
    y = np.tanh(2.2 * y / (np.max(np.abs(y)) + 1e-9))
    env = np.minimum(1.0, t / 0.008) * np.minimum(1.0, (seconds - t) / 0.06)
    return list(0.85 * y * env / (np.max(np.abs(y)) + 1e-9))


#: Stem's tuned toms (G minor friendly): GM note -> Hz
TOM_TUNING = {41: 87.31, 45: 98.0, 47: 116.54, 50: 146.83}


def synth_fx(folder):
    """Write Stem's synthesized one-shots into folder; returns their paths."""
    os.makedirs(folder, exist_ok=True)
    crash = _noise_crash()
    swell_len = int(48000 * 1.95)                     # 4 beats at ~123 bpm
    rev = list(reversed(crash[:swell_len]))
    fade = int(48000 * 0.01)                          # no click at the start
    rev = [v * min(1.0, i / fade) for i, v in enumerate(rev)]
    files = {"stem_noise_crash.wav": crash, "stem_reverse_crash.wav": rev,
             "stem_impact.wav": _impact(),
             "stem_air_horn.wav": _air_horn(0.85),
             "stem_air_horn_short.wav": _air_horn(0.16)}
    for note, hz in TOM_TUNING.items():
        files[f"stem_tom_{note}.wav"] = _tom(hz, seed=note)
    from stem import drumsynth
    files.update({fn: list(y) for fn, y in drumsynth.kit().items()})
    out = []
    for fn, data in files.items():
        p = os.path.join(folder, fn)
        _write_wav(p, data)
        out.append(p)
    return out


def drumkv1_state_xml(samples):
    """drumkv1's own state document: one <element> per note, as its
    saveElements writes it (parameters are matched by name on load)."""
    lines = ['<!DOCTYPE drumkv1>', '<elements>']
    for note, (path, params) in sorted(samples.items()):
        lines.append(f' <element index="{note}">')
        lines.append(f'  <sample index="0" name="GEN1_SAMPLE">{escape(path)}</sample>')
        if params:
            lines.append('  <params>')
            for k, v in params.items():
                lines.append(f'   <param name="{k}">{v:g}</param>')
            lines.append('  </params>')
        lines.append(' </element>')
    lines.append('</elements>')
    return "\n".join(lines) + "\n"


def _slug(name):
    return name.lower().replace(" ", "-")


#: drumkv1's global controls set by every kit: note-offs ignored (a 16th
#: note must not cut a clap or an open hat short; the choke group ends the
#: open hat) and velocity sensitivity up from 0.2, so ghost notes are soft
KIT_PORTS = {"DEF1_NOTEOFF": 0.0, "DEF1_VELOCITY": 0.7}


def preset_ttl(name, samples):
    state = base64.b64encode(drumkv1_state_xml(samples).encode()).decode()
    ports = "".join(f"""
    lv2:port [ lv2:symbol "{sym}" ; pset:value {val:.6f} ] ;""" for sym, val in KIT_PORTS.items())
    return f"""@prefix lv2: <http://lv2plug.in/ns/lv2core#> .
@prefix pset: <http://lv2plug.in/ns/ext/presets#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix state: <http://lv2plug.in/ns/ext/state#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

<{_slug(name)}.ttl>
    a pset:Preset ;
    lv2:appliesTo <{DRUMKV1_URI}> ;
    rdfs:label "{name}" ;
    rdfs:comment "{KITS[name]['about']}" ;{ports}
    state:state [
        <{DRUMKV1_URI}#state> "{state}"^^xsd:base64Binary
    ] .
"""


def install(dest=None, roots=None):
    """Write the bundle; returns {"bundle": path, "kits": [...], "skipped": {...}}."""
    dest = os.path.expanduser(dest or "~/.lv2")
    bundle = os.path.join(dest, BUNDLE)
    written, skipped, manifest = [], {}, [
        "@prefix lv2: <http://lv2plug.in/ns/lv2core#> .",
        "@prefix pset: <http://lv2plug.in/ns/ext/presets#> .",
        "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .", ""]
    files = {}
    synth_dir = os.path.join(bundle, "samples")
    synth_fx(synth_dir)
    for name in KITS:
        try:
            samples = kit_samples(name, roots, synth_dir)
        except LookupError as e:
            skipped[name] = str(e)
            continue
        fn = _slug(name) + ".ttl"
        files[fn] = preset_ttl(name, samples)
        manifest.append(f"<{fn}> a pset:Preset ; lv2:appliesTo <{DRUMKV1_URI}> ; "
                        f"rdfs:seeAlso <{fn}> .")
        written.append(name)
    if written:
        os.makedirs(bundle, exist_ok=True)
        for fn, text in files.items():
            with open(os.path.join(bundle, fn), "w") as f:
                f.write(text)
        with open(os.path.join(bundle, "manifest.ttl"), "w") as f:
            f.write("\n".join(manifest) + "\n")
    return {"bundle": bundle if written else None, "kits": written,
            "skipped": skipped}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m stem.kits")
    ap.add_argument("command", choices=["install", "list"])
    ap.add_argument("--dest", default=None, help="LV2 folder (default ~/.lv2)")
    ap.add_argument("--hydrogen-dir", action="append", default=[],
                    help="a folder of Hydrogen drumkits to read samples from "
                         "(repeatable; also STEM_HYDROGEN_DIRS)")
    a = ap.parse_args(argv)
    if a.command == "list":
        for name, k in KITS.items():
            print(f"{name}: {k['about']}")
        return 0
    missing = [d for d in a.hydrogen_dir if not os.path.isdir(os.path.expanduser(d))]
    for d in missing:
        print("not a folder:", d)
    roots = hydrogen_dirs(a.hydrogen_dir)
    if not roots:
        print("hydrogen-drumkits not found; install it (apt install "
              "hydrogen-drumkits) and drumkv1-lv2, then run this again, or "
              "point --hydrogen-dir at a folder of Hydrogen drumkits")
        return 1
    r = install(a.dest, roots=roots)
    for name in r["kits"]:
        print("installed", name)
    for name, why in r["skipped"].items():
        print("skipped", name, "-", why)
    if r["kits"]:
        print(f"wrote {r['bundle']}; restart Ardour so it lists the presets")
    return 0 if r["kits"] else 1


if __name__ == "__main__":
    sys.exit(main())
