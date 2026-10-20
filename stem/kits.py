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
    49: (BP, None, {"GEN1_ENVTIME": 1.0}),    # crash, looked up by name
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
}

_BY_NAME = {49: ("crash",), 51: ("ride",)}


def hydrogen_dirs():
    return [d for d in (os.path.expanduser(p) for p in HYDROGEN_DIRS)
            if os.path.isdir(d)]


def _find(kit, filename, note, roots):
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


def kit_samples(name, roots=None):
    """{note: (path, params)} for a kit, or raise LookupError naming what is
    missing. Optional notes (crash, ride) are dropped when not found."""
    roots = roots if roots is not None else hydrogen_dirs()
    out, missing = {}, []
    for note, (kit, filename, params) in sorted(KITS[name]["notes"].items()):
        p = _find(kit, filename, note, roots)
        if p:
            out[note] = (p, params)
        elif filename:
            missing.append(f"{kit}/{filename}")
    if missing:
        raise LookupError("missing samples: " + ", ".join(missing))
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
    for name in KITS:
        try:
            samples = kit_samples(name, roots)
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
    a = ap.parse_args(argv)
    if a.command == "list":
        for name, k in KITS.items():
            print(f"{name}: {k['about']}")
        return 0
    if not hydrogen_dirs():
        print("hydrogen-drumkits not found; install it (apt install "
              "hydrogen-drumkits) and drumkv1-lv2, then run this again")
        return 1
    r = install(a.dest)
    for name in r["kits"]:
        print("installed", name)
    for name, why in r["skipped"].items():
        print("skipped", name, "-", why)
    if r["kits"]:
        print(f"wrote {r['bundle']}; restart Ardour so it lists the presets")
    return 0 if r["kits"] else 1


if __name__ == "__main__":
    sys.exit(main())
