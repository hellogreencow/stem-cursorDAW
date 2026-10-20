"""Genre playbooks: what a producer would reach for, checked against what is
installed in this session.

``get_style_guide("deep house")`` answers the question a chat agent has
before its first call — which tempo, which sounds, which patterns, how the
track should unfold — with concrete tool calls, so "make me a deep house
groove" comes out as a produced groove instead of a default beat.
"""
from typing import Optional

from . import sounds

STYLES = {
    "deep_house": {
        "aliases": ["deep house", "deep-house", "deephouse", "house", "lofi house",
                    "lo-fi house", "soulful house"],
        "tempo": 122, "tempo_range": [118, 125], "meter": "4/4", "swing_percent": 56,
        "keys": ["A minor", "F minor", "D minor", "C minor", "Eb minor"],
        "progressions": [
            {"chords": "Am9 | Dm9", "feel": "the classic two-chord deep house vamp"},
            {"chords": "Fmaj7 | Em7 | Dm9 | Dm9", "feel": "falling, wistful"},
            {"chords": "Cm9 | Fm9 | Abmaj7 | G7#9", "feel": "dark, jazzy, tension at the end"},
            {"chords": "Dm11 | Gm9 | Cmaj9 | Fmaj7#11", "feel": "warm, open, a ii-V-I glow"},
            {"chords": "Ebm9 | Abm9", "feel": "late-night minor vamp"},
        ],
        "roles": {
            "drums": "house_drums", "bass": "bass", "keys": "keys",
            "organ": "organ", "pad": "pad", "riser": "fx",
        },
        "parts": {
            "drums": {"tool": "insert_drum_pattern",
                      "styles": {"intro": "deep_house_minimal", "groove": "deep_house",
                                 "second_groove": "deep_house_shuffle",
                                 "breakdown": "deep_house_break", "build": "house_build"},
                      "tip": "keep the kick tight (no timing humanize on 36); phrasing "
                             "varies the bars for you; parts=['kick','shaker'] then the "
                             "full groove makes an intro that builds"},
            "bass": {"tool": "insert_bassline", "style": "deep_house", "octave": 1,
                     "tip": "chords= the same symbols as the keys; sub register (G1-F#2); "
                            "pump it 5-7 dB from the kick track"},
            "keys": {"tool": "insert_chords", "rhythm": "stabs", "push": True,
                     "tip": "rhythm 'offbeat' or 'deep' for variety in the second groove; "
                            "a low-pass filter sweep opening over 8-16 bars"},
            "organ": {"tool": "insert_chords", "rhythm": "offbeat", "gate": 0.6,
                      "tip": "short off-beat organ stabs over the groove; voiced from 55 up"},
            "pad": {"tool": "insert_chords", "rhythm": "sustain",
                    "tip": "breakdown and outro; filter it down then open into the drop"},
        },
        "movement": [
            "add_sidechain_pump on bass, keys and pad, kick_track_id = the drums, "
            "depth 5-8 dB, release ~0.6 beats",
            "add_filter_sweep on keys: open from ~300 Hz to 18 kHz over the intro",
            "breakdown: drums to deep_house_break (no kick), pad on, keys filter closes "
            "to ~400 Hz with resonance ~2, then opens over the build (curve ease_in)",
            "build: house_build clap roll for 4 bars, riser (noise + high-pass sweep up), "
            "the last beat empty, then everything back on the 1",
            "add_effect reverb (Dragonfly Room Reverb, Decay 1.5-2.5 s, Low Cut 150) on keys, "
            "Dragonfly Hall Reverb on pad and riser; a synced "
            "delay (ACE Delay, Sync BPM on, Divisor 3 for dotted 8ths) on the organ",
        ],
        "arrangement": [
            {"section": "Intro", "bars": 16, "what": "kick + shaker 8 bars, then full drums; "
                                                    "keys enter filtered at bar 9"},
            {"section": "Groove", "bars": 16, "what": "drums, bass, keys stabs (filter open), pump"},
            {"section": "Breakdown", "bars": 12, "what": "no kick: break drums, pad, keys "
                                                       "filtered down, bass held sub or out"},
            {"section": "Build", "bars": 4, "what": "clap roll, riser, filter opening, last beat empty"},
            {"section": "Drop", "bars": 16, "what": "everything back + an extra layer (organ "
                                                  "stabs, shuffle drums)"},
            {"section": "Outro", "bars": 16, "what": "strip back to drums, keys filter closes"},
        ],
        "mix": {
            "balance": "kick and bass lead (bass 0-3 LU under the drums), keys 4-6 LU under, "
                       "hats never the loudest thing above 5 kHz",
            "low_end": "one bass in the sub register; pads and keys stay above ~150 Hz "
                       "(rootless voicings from D3 up); fold the bass to mono: "
                       "set_plugin_parameter Stereo Balance Control 'Channel Assignment' = 4 "
                       "(the pump's plugin; measured: zyn's analog bass is 0.91 correlated "
                       "below 150 Hz, mono after)",
        },
    },
}


def find_style(name: str) -> Optional[str]:
    key = name.strip().lower().replace("-", " ").replace("_", " ")
    for k, v in STYLES.items():
        if key == k.replace("_", " ") or key in v["aliases"]:
            return k
    for k, v in STYLES.items():
        if any(a in key for a in v["aliases"]) or k.replace("_", " ") in key:
            return k
    return None


def guide(style: str, instruments: list, effects: list) -> dict:
    k = find_style(style)
    if k is None:
        return {"error": f"no playbook for {style!r}; known: "
                         + ", ".join(s.replace("_", " ") for s in STYLES)}
    s = STYLES[k]
    installed = {}
    for i in instruments:
        installed[i.get("id")] = set(i.get("presets") or [])
    picks, missing = {}, []
    for part, role in s["roles"].items():
        choice = None
        for iid, preset, why in sounds.ROLE_PICKS.get(role, []):
            if iid in installed and (preset is None or preset in installed[iid]):
                choice = {"instrument_id": iid, "preset": preset, "why": why}
                off = sounds.sounding_offset(iid, preset)
                if off:
                    choice["sounding_octaves"] = off // 12
                break
        if choice:
            picks[part] = choice
        else:
            missing.append(part)
    eff_names = {e.get("name"): e.get("id") for e in effects}
    fx = {n: eff_names[n] for n in ("Calf Filter", "Stereo Balance Control",
                                     "Dragonfly Room Reverb", "ACE Delay") if n in eff_names}
    out = {"style": k, "tempo": s["tempo"], "tempo_range": s["tempo_range"],
           "meter": s["meter"], "swing_percent": s["swing_percent"], "keys": s["keys"],
           "progressions": s["progressions"], "instruments": picks, "parts": s["parts"],
           "movement": s["movement"], "arrangement": s["arrangement"], "mix": s["mix"],
           "effects_installed": fx}
    if missing:
        out["missing"] = missing
        out["install_hint"] = ("For the full sound on Debian/Ubuntu: apt install "
                               "zynaddsubfx-lv2 setbfree mda-lv2 drumkv1-lv2 hydrogen-drumkits "
                               "calf-plugins x42-plugins dragonfly-reverb-lv2, then "
                               "`python -m stem.kits install` and restart Ardour")
    if not fx.get("Calf Filter") or not fx.get("Stereo Balance Control"):
        out.setdefault("install_hint", "apt install calf-plugins x42-plugins for filter "
                                       "sweeps and sidechain pump, then restart Ardour")
    return out
