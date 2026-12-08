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
    # (2026-11-07) the dark / deep house drop: Oli heard v4's bright pluck over
    # major-sounding chords as "Mario Kart music". These roles carry a drop on
    # weight instead of brightness; the order is the live audition's (LIVE_ARDOUR.md,
    # "Dark drop").
    "dark_bass": [("Basses/Evilous", "audition 2026-11-07: weight and motion with little top: below 120 Hz "
                                     "-0.4 dB of the total, 1-6 kHz -15.5, centroid moves 376 Hz"),
                  ("Basses/Dist Bass 1", "gritty mids for a layer: 120-500 Hz -5.4 dB, 1-6 kHz -16.6"),
                  ("Basses/Doomsday", "big dark bass, 120-500 Hz -4.5 dB"),
                  ("Basses/Wide Bassline", "moving reese, but quiet (-24 dB RMS) and brighter (1-6 kHz -8.9)"),
                  ("Basses/Rumble", "almost pure sub (-0.1 dB below 120 Hz), very hot (+8.4 dBFS peak)"),
                  ("Basses/Behemoth", "sub with some low mids, hot")],
    "dark_stab": [("Keys/Soft Suitcase", "audition 2026-11-07: centroid 324 Hz, 1-6 kHz -20 dB, nothing under 120 Hz"),
                  ("Keys/EP 1", "darker electric piano"),
                  ("Keys/House Organ", "deep house organ stab"),
                  ("Polysynths/Smooth Stabs", "short polyphonic saw stab")],
    "dark_pad": [("Pads/Moody Statement", "audition 2026-11-07: centroid 359 Hz, 1-6 kHz -23.5 dB"),
                 ("Pads/Ghost Pad", "airy, haunted pad"),
                 ("Pads/Semihaunt", "haunted pad"),
                 ("Pads/Winter Warmer", "soft evolving pad"),
                 ("Pads/Distant", "distant pad")],
    # (2026-11-09) the warm palette (track_from_idea mood="deep"): Oli on the dark song,
    # "Weird instruments that don't flow. The steel drums is not the way to go". Live
    # audition (LIVE_ARDOUR.md "Warm palette"; one held note, then a held chord / legato
    # line, solo export): sustain = level 3 beats into a held note vs its peak, inharm =
    # partials' weighted distance from the harmonic series. Refused: anything that decays
    # while held (Mellow -21 dB, Fingered -29, EP 1 -24, Soft Suitcase -11: struck or
    # plucked), inharmonic (Slow 0.15, Stable 0.13, Pad 5 0.11, Fluff 0.27, Smoothy Hollow
    # 0.25) or bright (Pad 1 / Pad 3 / Sunday centroid 0.8-0.9 kHz, In The Distance 2.2 kHz).
    "warm_bass": [("Basses/Sub 3", "audition 2026-11-09: holds (-0.1 dB at 3 beats), harmonic (0.001), "
                                   "120-500 Hz -12 dB, 1-6 kHz -41; sounds an octave under the note"),
                  ("Basses/Bass 2", "holds, harmonic, 1-6 kHz -51; a 370 ms swell"),
                  ("Basses/Sub 2", "holds, harmonic, 1-6 kHz -61"),
                  ("Basses/Smoothie", "pure and round: 1-6 kHz -89 dB (may vanish on phones)")],
    "warm_pad": [("Pads/MKS-70 Warm Pad", "audition 2026-11-09: centroid 199 Hz, 1-6 kHz -27 dB, holds "
                                          "(-1.7), harmonic (0.015), 0.6 s attack, 1.3 s release"),
                 ("Pads/Ooh", "vocal 'ooh' pad: centroid 319 Hz, harmonic (0.001), 0.6 s attack, 1.0 s release"),
                 ("Pads/Safety", "centroid 356 Hz, 0.8 s attack, 1.5 s release"),
                 ("Pads/Still", "centroid 507 Hz, 0.3 s attack"),
                 ("Keys/Organ 1", "warm organ, centroid 271 Hz, but no release (0.02 s)")],
    # (2026-11-10) harmonics of a held E4 against its fundamental (H2..H8 summed):
    # Sine Lead -28 dB and Smoothness World Cup -25 dB are near-pure sines at
    # 330-520 Hz, a whistle (Calf Saturator "warm" moved them to -30 / -19);
    # Owl sounds an octave under the note with harmonics falling from -9 dB
    # (H2) to -28 (H8): -7 dB in all, centroid 226 Hz, 50 ms attack, 0.5 s release
    "warm_hook": [("Leads/Owl", "audition 2026-11-10: round and harmonic (H2 -9, H3 -17 dB; -7 dB in all, "
                                "inharm 0.003), holds (-1.6), 50 ms attack, 0.5 s release; sounds an "
                                "octave under the note"),
                  ("Leads/Sine Lead", "audition 2026-11-09: harmonic (0.0), 0.19 s attack, holds, "
                                      "0.44 s release, 1-6 kHz -60 dB; a near-pure sine (H2..H8 -28 dB): "
                                      "reads as a whistle up high"),
                  ("Leads/Smoothness World Cup", "harmonic, holds, 1-6 kHz -49 dB, 0.5 s release; hot"),
                  ("Leads/Butter", "harmonic, holds, 1-6 kHz -34 dB, fast attack, no release")],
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


def installed_presets(S, role: str) -> set:
    """The installed Stem presets of a role, through list_instruments with a
    query ("Stem <role>:"). (2026-11-07, live) list_instruments shows only an
    instrument's first 30 presets without a query, and Stem installs 39 for
    Surge XT, so a role late in the alphabet (sub, vox) looked missing."""
    prefix = preset_label(role, "x")[:-1]
    inst = (S("list_instruments", query=prefix) or {}).get("instruments") or []
    sx = next((e for e in inst if e.get("id") == SURGE_URI), None)
    return {p for p in (sx or {}).get("presets") or [] if p.startswith(prefix)}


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
