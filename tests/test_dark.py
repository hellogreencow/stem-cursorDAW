"""The dark drop (2026-11-07): track_from_idea(structure="hit", mood="dark").
Oli on the bright hit: "The drop sucks it sounds like Mario kart music".
Mock bridge only; the live run is in LIVE_ARDOUR.md ("Dark drop")."""
import numpy as np
import pytest

from stem import dark as DK
from stem import drumsynth as DS
from stem import ideas
from stem import kits
from stem import surge as SG
from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.tools import registry
import stem.tools.hum as TH

import os, sys
sys.path.insert(0, os.path.dirname(__file__))
from test_hit import G, _fake, _notes  # noqa: E402
from test_hit_sound import SURGE_PRESETS  # noqa: E402


def _dark_fake(calls, kit="Stem Deep Dark Kit", surge=True):
    base = _fake(calls)

    def ex(tool, **kw):
        if tool == "list_instruments":
            calls.append((tool, kw))
            inst = [{"id": kits.DRUMKV1_URI, "presets": [kit]}]
            if surge:
                inst.append({"id": SG.SURGE_URI, "presets": SURGE_PRESETS})
            return {"instruments": inst}
        return base(tool, **kw)
    return ex


def test_dark_progression_is_minor_ninths_not_the_kart_loop():
    drop, brk = DK.dark_progression(9)
    assert drop == "Am9 | Am9 | Dm9 | Dm9"
    assert brk == "Am11 | Fmaj7 | Dm9 | Em7"
    assert "maj" not in drop and drop != ideas.hit_progression(9, "minor")


def test_dark_bass_is_root_heavy_off_the_kick_and_low():
    b = DK.dark_bass(9, 0, 16)
    assert all(abs(n["start_beat"] - round(n["start_beat"])) > 1e-6 for n in b)   # never on a kick
    roots = {33, 38}                                                               # A1, D2
    assert sum(n["pitch"] in roots for n in b) / len(b) >= 0.85
    assert max(n["pitch"] for n in b) <= 38 + 12 and min(n["pitch"] for n in b) >= 33
    assert len([n for n in b if n["start_beat"] < 4]) <= 6
    # bars 1-2 on the i (A), bars 3-4 on the iv (D)
    assert {n["pitch"] for n in b if n["start_beat"] < 8} <= {33, 45}
    assert max(n["length_beats"] for n in b) <= DK.DARK_BASS_BEATS              # gaps for the kick
    assert 38 in {n["pitch"] for n in b if n["start_beat"] >= 8}
    assert {n["pitch"] - 12 for n in DK.dark_bass(9, 0, 4, octave=1)} <= {33, 45}
    s = DK.dark_sub(9, 0, 8)
    assert [n["start_beat"] for n in s] == [0.5, 2.5, 4.5, 6.5] and {n["pitch"] for n in s} == {33}
    assert all(n["length_beats"] <= 1.0 for n in s)          # room for the kick between them


def test_dark_motif_is_three_notes_minor_and_under_three_khz():
    m = DK.dark_motif(ideas.hook_rhythm(G), 9)
    assert len(m) == 12                                     # 4 phrases x 3 notes
    for k in range(4):
        assert len([n for n in m if 8 * k <= n["beat"] < 8 * k + 8]) == 3
    pcs = {n["pitch"] % 12 for n in m}
    assert pcs <= {(9 + d) % 12 for d in ideas.MINOR} and 0 in pcs   # C: the minor third
    hz = [440 * 2 ** ((n["pitch"] - 69) / 12) for n in m]
    assert max(hz) < 700 and len({n["pitch"] for n in m}) <= 5
    # an octave under the bright hit's lead
    lead = ideas.hit_hook(ideas.hook_rhythm(G), 9, "minor")
    assert np.median([n["pitch"] for n in m]) < np.median([n["pitch"] for n in lead])


def test_snare_roll_accelerates_and_leaves_a_beat_of_silence():
    r = DK.snare_roll(64, 80)
    steps = np.diff([n["start_beat"] for n in r])
    assert steps[0] == 0.5 and min(steps) == 0.125
    assert max(n["start_beat"] + n["length_beats"] for n in r) <= 79.0
    assert r[-1]["velocity"] > r[0]["velocity"]


def test_build_dark_shape():
    calls = []
    r = DK.build_dark(_dark_fake(calls), None, 9, groove=G, memo_path="/m.m4a",
                      memo_clip={"path": "/m.m4a", "start_s": 0, "end_s": 8})
    assert not r["errors"] and r["mood"] == "dark" and r["structure"] == "hit"
    names = [kw["name"] for t, kw in calls if t == "create_midi_track"]
    assert "Lead" not in names and "Lead Hi" not in names and "Beatbox" not in names
    assert {"Drums", "Hats", "Sub", "Bass", "Bass Grit", "Chords", "Pad"} <= set(names)
    presets = {kw["name"]: kw["preset"] for t, kw in calls if t == "create_midi_track"}
    assert presets["Bass"] == SG.preset_label("dark_bass", "Basses/Evilous")
    assert presets["Bass Grit"] == SG.preset_label("dark_bass", "Basses/Dist Bass 1")
    assert presets["Drums"] == "Stem Deep Dark Kit"
    # at most 3 drum parts at once: kick, clap, hats (the snare roll only in the builds)
    d = _notes(calls, "Drums")
    assert {n["pitch"] for n in d} == {36, 38, 39}
    assert all(64 <= n["start_beat"] < 80 or 192 <= n["start_beat"] < 208 for n in d if n["pitch"] == 38)
    # a beat of silence before each drop: no drum, bass or chop note in beat 79 / 207
    for drop in (80, 208):
        for t in ("Drums", "Bass", "Sub", "Hats"):
            assert not [n for n in _notes(calls, t) if drop - 1 <= n["start_beat"] < drop], (t, drop)
        gaps = [kw for t, kw in calls if t == "write_automation" and kw["parameter"] == "gain"
                and kw["track_id"] == "Bass"][0]["points"]
        assert {"beat": drop - 1, "value": -40} in gaps
    # the drop: kick + bass + chops; the second drop adds the grit layer and a second chop
    assert all(n["start_beat"] >= 208 for n in _notes(calls, "Bass Grit"))
    chops = [kw for t, kw in calls if t == "render_memo_chops"]
    assert [c["name"] for c in chops] == ["Vocal Chops", "Chop Answer"]
    assert all(n["beat"] >= 208 for n in chops[1]["notes"])
    assert any(80 <= n["beat"] < 144 for n in chops[0]["notes"])
    # chords: minor ninths voiced low, the Music bus never opens past ~3 kHz
    ch = [kw for t, kw in calls if t == "insert_chords"]
    assert all(kw["high"] <= 67 for kw in ch) and {"Am9 | Am9 | Dm9 | Dm9"} <= {kw["chords"] for kw in ch}
    music = [kw for t, kw in calls if t == "add_filter_sweep" and kw["track_id"] == "Music"][0]
    assert max(max(s["from_hz"], s["to_hz"]) for s in music["sweeps"]) <= 4000
    # the bass is saturated and its filter moves; everything pumps under the kick
    assert {kw["track_id"] for t, kw in calls if t == "add_drive"} >= {"Bass", "Bass Grit"}
    bs = [kw for t, kw in calls if t == "add_filter_sweep" and kw["track_id"] == "Bass"][0]["sweeps"]
    assert 16 <= len(bs) <= 32 and any(s["from_hz"] > s["to_hz"] for s in bs)
    assert {kw["track_id"] for t, kw in calls if t == "add_sidechain_pump"} >= {"Bass", "Sub", "Music", "Bass Grit"}
    # sections: the drop at 0:39 at 123 bpm
    drop = next(s for s in r["sections"] if s["name"] == "Drop")
    assert drop["beat"] == 80 and drop["time"].startswith("0:39")
    assert r["hook"][:3] == ["A4", "C5", "A4"]
    lim = [kw for t, kw in calls if t == "write_automation" and kw["track_id"] == "Master"
           and kw["parameter"] == "plugin"][0]
    assert lim["points"] == DK.dark_drive_points(DK.DARK_DRIVE)


def test_build_dark_needs_surge_and_falls_back_to_the_punch_kit():
    r = DK.build_dark(_dark_fake([], surge=False), None, 9, groove=G)
    assert "Surge XT" in r["error"]
    calls = []
    r = DK.build_dark(_dark_fake(calls, kit="Stem Punch House Kit"), None, 9, groove=G)
    assert not r["errors"] and r["instruments"]["kit"] == "Stem Punch House Kit"
    assert r["vocal"] == "none" and not [c for c in calls if c[0] == "render_memo_chops"]


def test_track_from_idea_mood_dark_defaults_to_a_minor_123(monkeypatch, tmp_path):
    from stem.ears import synth_hum as Y
    y, _ = Y.vocal_perc(seed=4, pitched=False)
    memo = Y.write(str(tmp_path / "groove.m4a"), y)
    calls = []
    monkeypatch.setattr(TH, "_x", lambda ctx: _dark_fake(calls))
    r = registry.execute("track_from_idea", {"groove_path": memo, "structure": "hit", "mood": "dark"},
                         ToolContext(bridge=MockBridge()))
    assert not r.get("error") and not r["errors"], r
    assert r["mood"] == "dark" and r["key"] == "A minor" and r["bpm"] == 123.0
    assert r["progression"] == "Am9 | Am9 | Dm9 | Dm9"
    assert [kw["memo_path"] for t, kw in calls if t == "render_memo_chops"] == [memo, memo]
    assert [kw["bpm"] for t, kw in calls if t == "set_tempo"] == [123.0]
    # key and tempo given win; the scale is always minor
    calls.clear()
    r = registry.execute("track_from_idea", {"groove_path": memo, "structure": "hit", "mood": "dark",
                                             "key": "D", "scale": "major", "bpm": 122, "vocal": "none"},
                         ToolContext(bridge=MockBridge()))
    assert r["key"] == "D minor" and r["progression"].startswith("Dm9") and r["bpm"] == 122
    assert not [c for c in calls if c[0] == "render_memo_chops"]


def test_dark_balance_and_kit():
    from stem.ears import critic as C
    b = C.BALANCE["dark"]
    assert C.style_key("dark") == "dark" and b["bass"] > C.BALANCE["hit"]["bass"]
    assert b["vocal"] - b["bass"] <= -1.0                                        # the bass over the hook
    assert b["vocal"] < C.BALANCE["hit"]["vocal"] and b["tops"] < C.BALANCE["hit"]["tops"]
    k = DS.kit()
    m = DS.measure(np.asarray(k["stem_dark_kick.wav"]))
    p = DS.measure(np.asarray(k["stem_punch_kick.wav"]))
    assert m["click_db"] < p["click_db"]                    # less click, more weight
    # tuned to A1: the tail's fundamental near 55 Hz
    x = np.asarray(k["stem_dark_kick.wav"])[int(0.12 * DS.SR):int(0.4 * DS.SR)]
    f = np.fft.rfftfreq(len(x), 1 / DS.SR)[np.argmax(np.abs(np.fft.rfft(x * np.hanning(len(x)))))]
    assert 50 < f < 60
    assert "Stem Deep Dark Kit" in kits.KITS
    notes = kits.KITS["Stem Deep Dark Kit"]["notes"]
    assert notes[36][1] == "stem_dark_kick.wav" and notes[39][1] == "stem_dark_clap.wav"


def test_surge_dark_roles():
    for role in ("dark_bass", "dark_stab", "dark_pad"):
        assert SG.pick(role) is not None
    assert SG.pick("dark_bass")[1] == SG.preset_label("dark_bass", "Basses/Evilous")
    assert SG.ROLE_PATCHES["dark_bass"][1][0] == "Basses/Dist Bass 1"


def _mtt():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "memo_to_track", os.path.join(os.path.dirname(__file__), "..", "scripts", "memo_to_track.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_memo_to_track_dark_roles_and_clip():
    mod = _mtt()
    roles = mod.auto_mix_roles({"mood": "dark", "vocal_tracks": ["Vocal Chops", "Chop Answer"]})
    assert roles == {"Drums": "kick", "Bass": "bass", "Sub": "bass", "Chords": "keys", "Pad": "pad",
                     "Hats": "tops", "Vocal Chops": "vocal"}
    assert "Lead" in mod.auto_mix_roles({"vocal_tracks": ["Vocal Chops"]})

    class A:
        clip_before, clip_length = 8.0, 25.0
    r = {"bpm": 123.0, "sections": [{"name": "Intro", "beat": 0}, {"name": "Drop", "beat": 80}]}
    ca = mod.clip_args(r, A)
    assert ca[0] == "-ss" and abs(float(ca[1]) - (80 * 60 / 123 - 8)) < 1e-3 and ca[3] == "25.000"
    src = open(os.path.join(os.path.dirname(__file__), "..", "scripts", "memo_to_track.py")).read()
    assert '"--mood"' in src and 'kw["mood"] = a.mood' in src


def test_memo_to_track_calibrate_uses_the_dark_drive(monkeypatch):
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

    class Args:
        ceiling, drop_lufs, render_dir, host_prefix = None, -10.0, "/r", ""
    out = mod.calibrate(Ctx(), {"mood": "dark", "drive": dict(DK.DARK_DRIVE), "sound": "surge"}, Args, Reg, Aud)
    assert out["measured"][0]["drive"] == DK.DARK_DRIVE["drop"]
    # every move is measured: 3 renders, the last one of the last drive
    assert len(out["measured"]) == 3 and out["measured"][-1]["drive"] == out["drive"]["drop"]
    pts = [kw["points"] for t, kw in writes if t == "write_automation"][-1]
    assert pts == DK.dark_drive_points(out["drive"]) and out["drive"]["drop"] > DK.DARK_DRIVE["drop"]


def test_presets_past_the_first_30_are_found_by_role():
    """Live 2026-11-07: list_instruments shows an instrument's first 30 presets;
    with 39 Stem presets installed for Surge XT, 'Stem sub: Sub 1' was cut off
    and both the hit and the dark drop refused to build."""
    from stem.tools.core import PRESETS_SHOWN
    calls = []

    def S(tool, **kw):
        calls.append((tool, kw))
        ps = sorted(SURGE_PRESETS)
        q = (kw.get("query") or "").casefold()
        if q:
            ps = [p for p in ps if q in p.casefold()]
        return {"instruments": [{"id": SG.SURGE_URI, "presets": ps[:PRESETS_SHOWN]},
                                {"id": kits.DRUMKV1_URI, "presets": ["Stem Deep Dark Kit", "Stem Punch House Kit"]}]}
    assert len(SURGE_PRESETS) > PRESETS_SHOWN
    assert SG.preset_label("sub", "Basses/Sub 1") not in sorted(SURGE_PRESETS)[:PRESETS_SHOWN]
    assert SG.installed_presets(S, "sub") == {SG.preset_label("sub", "Basses/Sub 1")}
    I = DK.dark_instruments(S)
    assert I and I["sub"]["preset"] == SG.preset_label("sub", "Basses/Sub 1")
    assert ideas.surge_instruments(S) is not None


def test_bass_parts_are_written_an_octave_up_for_the_surge_patches():
    """Live 2026-11-07: Sub 1 and Evilous sound an octave under the note
    (36.7 Hz for a D2); the build writes them an octave up so they sound
    at A1 / D2, and the grit layer an octave above that."""
    calls = []
    DK.build_dark(_dark_fake(calls), None, 9, groove=G)
    o = DK.DARK_BASS_OCTAVE
    assert o == 1
    assert {n["pitch"] for n in _notes(calls, "Sub")} == {33 + 12, 38 + 12}
    assert min(n["pitch"] for n in _notes(calls, "Bass")) == 33 + 12
    assert min(n["pitch"] for n in _notes(calls, "Bass Grit")) == 33 + 24
    eq = {kw["track_id"]: kw["bands"] for t, kw in calls if t == "add_eq"}
    assert eq["Drums"][0]["freq_hz"] == 2300 and eq["Drums"][0]["gain_db"] < 0


def test_eq_cut_says_why_it_did_not_merge(monkeypatch):
    from stem.tools import ears as E
    seen = []

    def fake(args, ctx):
        seen.append(args)
        return {"bands": [{"section": "1", "replaced": {"Frequency 1": 2000.0, "Gain 1": -9.0}}],
                "action_id": "a"}
    monkeypatch.setattr(E, "_run_add_eq", fake)
    r, g = E._eq_cut(None, "Lead", {"kind": "bell", "freq_hz": 500.0, "gain_db": -4.8, "cap_db": -9.0})
    assert g == -4.8 and r["merge"] == {"section": "1", "old_freq_hz": 2000.0, "old_gain_db": -9.0, "merged": False}

    def boom(args, ctx):
        return {"bands": [{"section": "1", "replaced": {"Frequency 1": "x", "Gain 1": -9.0}}], "action_id": "a"}
    monkeypatch.setattr(E, "_run_add_eq", boom)
    r, g = E._eq_cut(None, "Lead", {"kind": "bell", "freq_hz": 500.0, "gain_db": -4.8})
    assert "ValueError" in r["merge_error"] and r["action_id"] == "a"
