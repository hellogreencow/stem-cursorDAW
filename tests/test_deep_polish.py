"""Polishing the warm palette (2026-11-10): the intro and breakdown no longer
drop out (shaker + bass, a wider pad, a calibrated drive), an untuned kick,
the bass and hook in step with the pad's loop. Mock bridge only; the live
run is in LIVE_ARDOUR.md ("Warm palette v2")."""
import os
import sys

import numpy as np
import pytest

from stem import deep as DP
from stem import dark as DK
from stem import drumsynth as DS
from stem import kits

sys.path.insert(0, os.path.dirname(__file__))
from test_hit import _notes  # noqa: E402
from test_dark import _dark_fake, _mtt  # noqa: E402


def _build(kit=DP.DEEP_KIT, **kw):
    calls = []
    r = DP.build_deep(_dark_fake(calls, kit=kit), 9, log=[], **kw)
    return r, calls


def _chord_at(beat, loop_start):
    """the pad's chord (root offset) sounding at `beat` in a loop started at loop_start"""
    return DP.DEEP_LOOP[int((beat - loop_start) // 8) % 4][0]


# ------------------------------------------------------------------ the kick

def test_deep_kick_is_short_and_barely_pitched():
    k = DS.kit()
    deep, darkk = DS.tonal_ring(k["stem_deep_kick.wav"]), DS.tonal_ring(k["stem_dark_kick.wav"])
    assert 48 <= deep["f0_hz"] <= 56                       # centred ~50-55 Hz
    assert darkk["ring_ms"] >= 400 and darkk["at_150ms_db"] > -6    # the A1 that held under F/D/E
    assert deep["ring_ms"] <= 250 and deep["at_150ms_db"] <= -12
    assert deep["ring_ms"] < darkk["ring_ms"] / 2
    # (live 2026-11-10) a thinner first take made auto_mix raise the drums and
    # the drop's 0.8-4 kHz went +5-8 dB over the reference: the low end stays
    # within 1.5 dB of the dark kick's, the knock/click no more than its
    def band(x, a, b):
        X = np.abs(np.fft.rfft(x)) ** 2
        f = np.fft.rfftfreq(len(x), 1 / DS.SR)
        return 10 * np.log10(X[(f >= a) & (f < b)].sum() / len(x) ** 2)
    dp, dk = k["stem_deep_kick.wav"], k["stem_dark_kick.wav"]
    assert band(dp, 20, 120) > band(dk, 20, 120) - 1.5
    assert band(dp, 800, 4000) - band(dp, 20, 120) <= band(dk, 800, 4000) - band(dk, 20, 120)
    m = DS.measure(k["stem_deep_kick.wav"])
    assert m["attack_ms"] < 3 and m["low_share_db"] > -3     # still a kick: fast, low


def test_tonal_ring_on_a_held_sine_and_silence_after_a_click():
    sr = DS.SR
    t = np.arange(int(0.5 * sr)) / sr
    held = np.sin(2 * np.pi * 55 * t)
    r = DS.tonal_ring(held)
    assert abs(r["f0_hz"] - 55) < 2 and r["ring_ms"] >= 450 and r["at_150ms_db"] > -3
    short = held * np.exp(-t / 0.02)
    assert DS.tonal_ring(short)["ring_ms"] < 150


def test_deep_round_kit_swaps_only_the_kick():
    dr, dd = kits.KITS[DP.DEEP_KIT]["notes"], kits.KITS[DK.DARK_KIT]["notes"]
    assert dr[36][1] == "stem_deep_kick.wav"
    assert {n: v for n, v in dr.items() if n != 36} == {n: v for n, v in dd.items() if n != 36}
    assert "no held pitch" in kits.KITS[DP.DEEP_KIT]["about"]


def test_build_deep_prefers_the_round_kit_and_falls_back():
    r, calls = _build()
    presets = {kw["name"]: kw["preset"] for t, kw in calls if t == "create_midi_track"}
    assert presets["Drums"] == DP.DEEP_KIT and presets["Shaker"] == DP.DEEP_KIT
    r, calls = _build(kit=DK.DARK_KIT)                       # an older install: still builds
    presets = {kw["name"]: kw["preset"] for t, kw in calls if t == "create_midi_track"}
    assert presets["Drums"] == DK.DARK_KIT and not r.get("errors")


# ------------------------------------------------------- in step with the pad

def test_loop_index():
    assert DP.loop_index(32, None) == 0
    assert DP.loop_index(8, 0) == 1 and DP.loop_index(192, 144) == 2 and DP.loop_index(176, 144) == 0


def test_bass_and_hook_follow_the_chord_that_is_sounding():
    b = DP.deep_bass(9, 192, 204, loop_start=144)            # build 2 enters on Dm9
    assert DP.FLATS[b[0]["pitch"] % 12] == "D"
    assert DP.FLATS[DP.deep_bass(9, 192, 200)[0]["pitch"] % 12] == "A"   # default unchanged
    h = DP.deep_hook(9, 160, 176, loop_start=144)            # breakdown hook over Dm9 -> Em11
    assert DP.FLATS[h[0]["pitch"] % 12] == "C"               # the Dm9 phrase (C B -> A)


def test_every_bass_root_matches_the_pad_in_the_built_song():
    r, calls = _build()
    ch, bs = _notes(calls, "Chords"), _notes(calls, "Bass")
    chord_starts = sorted({n["start_beat"] for n in ch})

    def pad_root_at(beat):
        # the pad's root: the lowest-but-shared voicing reveals it; compare by loop membership
        sounding = {n["pitch"] % 12 for n in ch if n["start_beat"] <= beat < n["start_beat"] + n["length_beats"]}
        return sounding
    roots = {0: {"G", "B", "C", "E"}, 8: {"G", "A", "C", "E"}, 5: {"F", "A", "C", "E"}, 7: {"G", "A", "D", "E"}}
    for n in bs:
        if n["start_beat"] % 8 not in (0.5,):                # the root lands on the & of 1
            continue
        names = {DP.FLATS[p] for p in pad_root_at(n["start_beat"] + 0.25)}
        root = DP.FLATS[n["pitch"] % 12]
        # the bass root is a chord tone of the voicing sounding (Am9 G B C E: A is the root, not voiced)
        expect = {"A": {"G", "B", "C", "E"}, "F": {"G", "A", "C", "E"}, "D": {"F", "A", "C", "E"},
                  "E": {"G", "A", "D", "E"}}[root]
        assert names == expect, (n["start_beat"], root, names)
    assert chord_starts


# ------------------------------------------------------ no more dropouts

def test_intro_and_breakdown_carry_shaker_and_bass():
    r, calls = _build()
    sh, bs = _notes(calls, "Shaker"), _notes(calls, "Bass")
    inside = lambda ns, a, b: [n for n in ns if a <= n["start_beat"] < b]
    assert inside(sh, DP.H_INTRO, DP.H_VERSE) and inside(bs, DP.H_INTRO, DP.H_VERSE)
    assert inside(sh, DP.H_BREAK, DP.H_BUILD2) and inside(bs, DP.H_BREAK, DP.H_BUILD2)
    assert max(n["velocity"] for n in inside(sh, DP.H_INTRO, DP.H_VERSE)) < \
        max(n["velocity"] for n in inside(sh, DP.H_DROP, DP.H_BREAK))     # softer than the drop
    assert not inside(_notes(calls, "Drums"), DP.H_INTRO, DP.H_VERSE)    # no kick before the verse
    sw = [kw for t, kw in calls if t == "add_filter_sweep" and kw["track_id"] == "Music"][0]["sweeps"]
    assert sw[0]["from_hz"] >= 900 and sw[0]["to_hz"] >= 1400           # was 500 -> 1000


def test_deep_drive_points_hold_the_intro_and_breakdown():
    D = dict(DP.DEEP_DRIVE)
    pts = DP.deep_drive_points(D)
    at = lambda beat: [p["value"] for p in pts if p["beat"] == beat]
    assert at(0) == [D["intro"]] and at(DP.H_VERSE - 0.05) == [D["intro"]] and at(DP.H_VERSE) == [D["pre"]]
    assert at(DP.H_BREAK) == [D["break"]] and at(DP.H_BUILD2 - 0.05) == [D["break"]]
    assert at(DP.H_BUILD2) == [D["build2"]] and at(DP.H_DROP2) == [D["drop"] + D["drop2_offset"]]
    beats = [p["beat"] for p in pts]
    assert beats == sorted(beats)
    # without the new keys it is the dark curve's shape
    old = {"pre": 1.0, "build": 3.5, "drop": 7.0, "break": 2.0, "drop2_offset": -0.5}
    o = DP.deep_drive_points(old)
    assert o[0]["value"] == 1.0 and [p for p in o if p["beat"] == DP.H_BUILD2][0]["value"] == 2.0
    r, calls = _build()
    w = [kw for t, kw in calls if t == "write_automation" and kw.get("plugin_parameter") == "Input Gain"]
    assert w[0]["points"] == pts
    assert [kw for t, kw in calls if t == "add_master_chain"][0]["drive_db"] == D["intro"]


def test_quiet_targets_sit_under_the_drops():
    keys = [k for k, _, _, _ in DP.DEEP_QUIET_LUFS]
    assert keys == ["intro", "pre", "break"]
    for k, a, b, t in DP.DEEP_QUIET_LUFS:
        assert -17 <= t <= -14 and a < b


class _Args:
    ceiling, drop_lufs, render_dir, host_prefix = None, -10.2, "/r", ""


def _quiet_run(levels, gain_is_linear=True, passes=2):
    """levels: {drive key: LUFS at drive 0}; the fake render measures level + drive."""
    mod = _mtt()
    writes, renders = [], []
    state = {"D": dict(DP.DEEP_DRIVE)}
    names = {f"quiet_{k}": k for k in levels}

    class B:
        def render_audio(self, a, b, d, n):
            renders.append((a, b, n))
            return {"file": "/" + n}

    class Ctx:
        bridge = B()

    class Reg:
        @staticmethod
        def execute(tool, kw, ctx):
            writes.append((tool, kw))
            return {}

    class Aud:
        last = None

        @staticmethod
        def load(p):
            Aud.last = p.strip("/")[:-1]
            return np.zeros((10, 2)), 48000

        @staticmethod
        def integrated_lufs(x, sr):
            key = names[Aud.last]
            return levels[key] + state["D"][key]

    def reg_exec(tool, kw, ctx):
        writes.append((tool, kw))
        # read back the drive the session now has from the points written
        pts = kw["points"]
        state["D"]["intro"] = pts[0]["value"]
        state["D"]["pre"] = [p for p in pts if p["beat"] == DP.H_VERSE][0]["value"]
        state["D"]["break"] = [p for p in pts if p["beat"] == DP.H_BREAK][0]["value"]
        return {}
    Reg.execute = staticmethod(reg_exec)
    out = mod.calibrate_quiet(Ctx(), {"mood": "deep"}, _Args, Reg, Aud, dict(DP.DEEP_DRIVE), passes=passes)
    return out, writes, renders


def test_calibrate_quiet_moves_each_section_to_its_target_and_measures_again():
    out, writes, renders = _quiet_run({"intro": -21.0, "pre": -17.0, "break": -20.0})
    t = {k: v for k, _, _, v in DP.DEEP_QUIET_LUFS}
    last = out["measured"][-1]
    for k in t:
        assert abs(last[k]["lufs"] - t[k]) < 0.5, (k, last)
    assert len(out["measured"]) == 2 and len(renders) == 6
    assert {(a, b) for a, b, _ in renders} == {(DP.H_INTRO, DP.H_VERSE), (DP.H_VERSE, DP.H_BUILD),
                                              (DP.H_BREAK, DP.H_BUILD2)}
    pts = [kw["points"] for tool, kw in writes if tool == "write_automation"][-1]
    assert pts == DP.deep_drive_points(out["drive"])


def test_calibrate_quiet_clamps_and_stops_when_on_target():
    out, writes, renders = _quiet_run({"intro": -60.0, "pre": -14.5 - DP.DEEP_DRIVE["pre"],
                                       "break": -15.5 - DP.DEEP_DRIVE["break"]})
    assert out["drive"]["intro"] == 20.0                   # clamped, not +40 dB
    assert out["drive"]["pre"] == DP.DEEP_DRIVE["pre"] and out["drive"]["break"] == DP.DEEP_DRIVE["break"]
    out, writes, renders = _quiet_run({"intro": -16.0 - DP.DEEP_DRIVE["intro"], "pre": -14.5 - DP.DEEP_DRIVE["pre"],
                                       "break": -15.5 - DP.DEEP_DRIVE["break"]})
    assert len(out["measured"]) == 1 and not [w for w in writes if w[0] == "write_automation"]


def test_memo_to_track_quiet_flags():
    src = open(os.path.join(os.path.dirname(__file__), "..", "scripts", "memo_to_track.py")).read()
    assert '"--quiet-offset"' in src and '"--no-quiet"' in src and "calibrate_quiet(" in src
    mod = _mtt()
    import argparse
    assert callable(mod.calibrate_quiet)


def test_calibrate_uses_the_deep_drive_points():
    mod = _mtt()
    writes = []

    class B:
        def render_audio(self, a, b, d, n):
            return {"file": "/x.wav"}

    class Ctx:
        bridge = B()

    class Reg:
        @staticmethod
        def execute(tool, kw, ctx):
            writes.append((tool, kw))
            return {}

    class Aud:
        @staticmethod
        def load(p):
            return np.zeros((10, 2)), 48000

        @staticmethod
        def integrated_lufs(x, sr):
            return -12.0
    out = mod.calibrate(Ctx(), {"mood": "deep", "drive": dict(DP.DEEP_DRIVE), "sound": "surge"}, _Args, Reg, Aud)
    pts = [kw["points"] for t, kw in writes if t == "write_automation"][-1]
    assert pts == DP.deep_drive_points(out["drive"]) and out["drive"]["intro"] == DP.DEEP_DRIVE["intro"]


# ------------------------------------------------------------ the hook

@pytest.mark.parametrize("m,whistle", [
    ({"f0": 329.6, "harm_db": -28.2}, True),     # Sine Lead (audition 2026-11-10)
    ({"f0": 329.6, "harm_db": -24.8}, True),     # Smoothness World Cup
    ({"f0": 329.6, "harm_db": -7.0}, False),     # Owl, written an octave up
    ({"f0": 110.0, "harm_db": -30.0}, False),    # a sub bass is not a whistle
    ({"f0": None, "harm_db": -30.0}, False),
])
def test_reads_as_whistle(m, whistle):
    assert DP.reads_as_whistle(m) is whistle


def test_hook_is_owl_written_an_octave_up_so_it_sounds_e4_to_c5():
    from stem import surge as SG
    assert DP.DEEP_PREFER["hook"] == "Leads/Owl"
    assert DP.hook_octave(SG.preset_label("warm_hook", "Leads/Owl")) == 1
    assert DP.hook_octave(SG.preset_label("warm_hook", "Leads/Sine Lead")) == 0
    r, calls = _build()
    presets = {kw["name"]: kw["preset"] for t, kw in calls if t == "create_midi_track"}
    assert presets["Hook"] == SG.preset_label("warm_hook", "Leads/Owl")
    hk = _notes(calls, "Hook")
    written = [n["pitch"] for n in DP.deep_hook(9, 0, 32)]
    assert min(n["pitch"] for n in hk) == min(written) + 12          # E5 written -> E4 sounding
    assert max(n["pitch"] for n in hk) == max(written) + 12
    assert r["hook_written_octave_up"] == 1 and r["hook"][0] == "E4"
    # still slow: as many notes and as long as before
    assert all(n["length_beats"] >= 1.0 for n in hk)


def test_hook_falls_back_to_sine_lead_at_its_written_octave_when_owl_is_missing():
    from stem import surge as SG
    from test_hit_sound import SURGE_PRESETS
    calls = []
    base = _dark_fake(calls, kit=DP.DEEP_KIT)

    def ex(tool, **kw):
        r = base(tool, **kw)
        if tool == "list_instruments":
            for e in r["instruments"]:
                if e["id"] == SG.SURGE_URI:
                    e["presets"] = [p for p in e["presets"] if not p.endswith(": Owl")]
        return r
    r = DP.build_deep(ex, 9, log=[])
    presets = {kw["name"]: kw["preset"] for t, kw in calls if t == "create_midi_track"}
    assert presets["Hook"] == SG.preset_label("warm_hook", "Leads/Sine Lead")
    assert max(n["pitch"] for n in _notes(calls, "Hook")) <= 72

