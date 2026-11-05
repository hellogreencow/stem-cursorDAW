"""Surge XT (GPL-3, surge-synthesizer.github.io) as Stem's synth engine.

Stem's stock instruments (MDA DX10/JX10, Calf Monosynth, ZynAddSubFX banks)
are where Oli's "your song sounds like shit" came from. Surge XT is a modern,
open-source synth with ~700 factory patches. Its LV2 build exposes only one
preset ("Program 0"), so Stem writes its own LV2 preset bundle: one preset
per role pick, each carrying a factory patch as the plugin's saved state.

How the state works (checked 2026-11-04 on Surge XT 1.3.4 / Ardour 9.8):
Surge XT's LV2 is a JUCE plugin. JUCE saves the plugin's
getStateInformation() under the key <plugin uri>:StateString as a string in
JUCE's own base64 dialect (MemoryBlock::toBase64Encoding: "<bytes>." then
6-bit groups taken LSB-first, alphabet ".A-Za-z0-9+"). Surge's state is the
raw patch: a factory .fxp file minus its 60-byte VST fxChunkSetCustom header
(the data that starts with the "sub3" tag). So a preset is that string in
state:state, and loading it in Ardour loads the factory patch.

    python -m stem.surge install [--dest ~/.lv2] [--patches /usr/share/surge-xt/patches_factory]

then restart Ardour; list_instruments shows Surge XT with "Stem <role>: <patch>"
presets. Install Surge XT itself from the official release .deb
(github.com/surge-synthesizer/releases-xt, 1.3.4, installs /usr/lib/lv2/Surge XT.lv2).
"""
from typing import Optional
import argparse
import os
import re
import sys

SURGE_URI = "https://surge-synthesizer.github.io/lv2/surge-xt"
STATE_KEY = SURGE_URI + ":StateString"
BUNDLE = "stem-surge.lv2"
PRESET_PREFIX = "Stem "
FACTORY_DIRS = ("/usr/share/surge-xt/patches_factory",
                "/usr/local/share/surge-xt/patches_factory",
                "~/.local/share/surge-xt/patches_factory")
FXP_HEADER = 60
JUCE_B64 = ".ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+"

#: role -> [(factory category/patch, why)], best first. ROLE_NOTES says how
#: each pick was chosen; the measured numbers are in LIVE_ARDOUR.md ("Surge XT").
ROLE_PATCHES = {
    "pluck_lead": [("Plucks/Nice Pluck 3", "brightest pluck: centroid 2.2 kHz, most 2-6 kHz presence "
                                           "(-4 dB of the total): cuts through a drop"),
                   ("Plucks/Sync Pluck", "bright sync pluck, centroid 1.9 kHz"),
                   ("Plucks/Nice Pluck 1", "rounder pluck, centroid 0.7 kHz"),
                   ("Plucks/Saw Pluck", "saw pluck, centroid 1.2 kHz"),
                   ("Plucks/Trancy", "trance pluck, loud, centroid 0.9 kHz")],
    "lead": [("Leads/Classic Lead 1", "classic mono saw lead"),
             ("Leads/Sine Lead", "soft sine lead")],
    "stabs": [("Polysynths/Smooth Stabs", "short polyphonic saw stab, little under 150 Hz (-25 dB), "
                                          "leaves the low end to the bass"),
              ("Polysynths/Super Jupiter", "wide detuned supersaw"),
              ("Polysynths/Anthemish 1", "big anthem supersaw")],
    "pad": [("Pads/MKS-70 Warm Pad", "warm, slow analog pad, the widest pick (side -9.6 dB)"),
            ("Pads/Winter Warmer", "soft evolving pad"),
            ("Pads/Pad 1", "plain analog pad")],
    "bass": [("Basses/Rubber Bass", "plucky house bass: body under 150 Hz plus a mid bite "
                                    "(-20 dB at 0.5-2 kHz) so it reads on phones; ~14 dB hotter "
                                    "than the other picks, start its fader low"),
             ("Basses/Bass 1", "similar bite, a little softer"),
             ("Basses/Deep End", "deep, round, almost no mids (-45 dB)"),
             ("Basses/Sub 1", "pure sub")],
    "sub": [("Basses/Sub 1", "pure sub")],
    "reese": [("Basses/Wide Bassline", "moving, detuned bass")],
    "keys": [("Keys/DX EP", "FM electric piano: most of it 0.5-2 kHz, chords read clearly"),
             ("Keys/EP 1", "darker electric piano"),
             ("Keys/Soft Suitcase", "soft suitcase Rhodes, darkest")],
    "vox": [("Pads/Synth Choir MW O-Ah", "synth choir, vowel-like"),
            ("Leads/Vocal Lead", "formant lead that reads as a voice")],
}


def juce_base64(data: bytes) -> str:
    """JUCE MemoryBlock::toBase64Encoding."""
    n = len(data)
    nchars = (n * 8 + 5) // 6
    bits = []
    for byte in data:                       # LSB-first bit stream
        bits.extend((byte >> k) & 1 for k in range(8))
    bits.extend([0] * (nchars * 6 - len(bits)))
    out = []
    for i in range(nchars):
        b = bits[i * 6:i * 6 + 6]
        out.append(JUCE_B64[b[0] | b[1] << 1 | b[2] << 2 | b[3] << 3 | b[4] << 4 | b[5] << 5])
    return f"{n}." + "".join(out)


def juce_base64_decode(s: str) -> bytes:
    n, _, body = s.partition(".")
    n = int(n)
    bits = []
    for ch in body:
        c = JUCE_B64.index(ch)
        bits.extend((c >> k) & 1 for k in range(6))
    out = bytearray(n)
    for i in range(n):
        b = bits[i * 8:i * 8 + 8]
        out[i] = sum(bit << k for k, bit in enumerate(b))
    return bytes(out)


def patch_state(fxp: bytes) -> bytes:
    """The raw Surge patch (what getStateInformation returns) from a .fxp."""
    if fxp[:4] == b"CcnK":
        i = fxp.find(b"sub3")
        return fxp[i if i >= 0 else FXP_HEADER:]
    if fxp[:4] == b"sub3":
        return fxp
    raise ValueError("not a Surge patch (.fxp)")


def preset_label(role: str, patch: str) -> str:
    return f"{PRESET_PREFIX}{role}: {patch.split('/')[-1]}"


def _slug(s):
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_").lower()


def find_factory(roots=None):
    for r in list(roots or []) + list(FACTORY_DIRS):
        r = os.path.expanduser(r)
        if os.path.isdir(r):
            return r
    return None


def preset_ttl(label: str, state: str) -> str:
    return f"""@prefix lv2: <http://lv2plug.in/ns/lv2core#> .
@prefix pset: <http://lv2plug.in/ns/ext/presets#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix state: <http://lv2plug.in/ns/ext/state#> .

<{_slug(label)}.ttl>
    a pset:Preset ;
    lv2:appliesTo <{SURGE_URI}> ;
    rdfs:label "{label}" ;
    state:state [
        <{STATE_KEY}> "{state}"
    ] .
"""


def presets(roles=None):
    """[(role, patch, label)] for every pick (deduplicated by label)."""
    out, seen = [], set()
    for role, picks in ROLE_PATCHES.items():
        if roles and role not in roles:
            continue
        for patch, _why in picks:
            lab = preset_label(role, patch)
            if lab not in seen:
                seen.add(lab)
                out.append((role, patch, lab))
    return out


def install(dest=None, factory=None, extra=None):
    """Write the preset bundle. extra: [(role, patch)] beyond ROLE_PATCHES.
    Returns {"bundle", "presets", "skipped"}."""
    root = find_factory([factory] if factory else None)
    if not root:
        return {"bundle": None, "presets": [], "skipped": {"*": "Surge XT factory patches not found"}}
    dest = os.path.expanduser(dest or "~/.lv2")
    bundle = os.path.join(dest, BUNDLE)
    items = presets() + [(r, p, preset_label(r, p)) for r, p in (extra or [])]
    files, written, skipped = {}, [], {}
    manifest = ["@prefix lv2: <http://lv2plug.in/ns/lv2core#> .",
                "@prefix pset: <http://lv2plug.in/ns/ext/presets#> .",
                "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .", ""]
    for role, patch, label in items:
        path = os.path.join(root, patch + ".fxp")
        try:
            raw = patch_state(open(path, "rb").read())
        except (OSError, ValueError) as e:
            skipped[label] = str(e)
            continue
        fn = _slug(label) + ".ttl"
        if fn in files:
            continue
        files[fn] = preset_ttl(label, juce_base64(raw))
        manifest.append(f"<{fn}> a pset:Preset ; lv2:appliesTo <{SURGE_URI}> ; rdfs:seeAlso <{fn}> .")
        written.append(label)
    if written:
        os.makedirs(bundle, exist_ok=True)
        for f in os.listdir(bundle):
            if f.endswith(".ttl"):
                os.remove(os.path.join(bundle, f))
        for fn, text in files.items():
            with open(os.path.join(bundle, fn), "w") as f:
                f.write(text)
        with open(os.path.join(bundle, "manifest.ttl"), "w") as f:
            f.write("\n".join(manifest) + "\n")
    return {"bundle": bundle if written else None, "presets": written, "skipped": skipped}


def pick(role: str, available=None, prefer: Optional[str] = None):
    """(SURGE_URI, preset label) for a role: `prefer` (a factory patch of the
    role's list) when its preset is available, else the first pick whose
    preset is available (all when available is None); None when the role is
    unknown."""
    picks = ROLE_PATCHES.get(role, [])
    if prefer and any(p == prefer for p, _ in picks):
        lab = preset_label(role, prefer)
        if available is None or lab in available:
            return SURGE_URI, lab
    for patch, _why in picks:
        lab = preset_label(role, patch)
        if available is None or lab in available:
            return SURGE_URI, lab
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m stem.surge")
    ap.add_argument("command", choices=["install", "list"])
    ap.add_argument("--dest", default=None)
    ap.add_argument("--patches", default=None, help="Surge XT patches_factory folder")
    ap.add_argument("--extra", action="append", default=[], help="role=Category/Patch")
    a = ap.parse_args(argv)
    if a.command == "list":
        for role, patch, lab in presets():
            print(f"{role:12s} {lab}")
        return 0
    extra = [tuple(e.split("=", 1)) for e in a.extra]
    r = install(a.dest, a.patches, extra)
    print(f"wrote {r['bundle']} ({len(r['presets'])} presets); restart Ardour so it lists them")
    for k, v in r["skipped"].items():
        print("skipped", k, v)
    return 0 if r["bundle"] else 1


if __name__ == "__main__":
    sys.exit(main())
