"""The warm palette (2026-11-09): track_from_idea(structure="hit", mood="deep").
Oli on the dark song: "Weird instruments that don't flow. The steel drums is
not the way to go". Mock bridge only; the live run is in LIVE_ARDOUR.md
("Warm palette")."""
import os
import sys

import pytest

from stem import deep as DP
from stem import dark as DK
from stem import surge as SG
from stem.ears import critic

sys.path.insert(0, os.path.dirname(__file__))
from test_hit import _notes  # noqa: E402
from test_dark import _dark_fake  # noqa: E402

A_MINOR = {9, 11, 0, 2, 4, 5, 7}


def _build(**kw):
    calls = []
    r = DP.build_deep(_dark_fake(calls), 9, log=[], **kw)
    return r, calls


def test_the_loop_is_voice_led_with_two_voices_held_across_every_change():
    vs = DP.deep_voicings(9)
    names = [[DP.FLATS[p % 12] for p in v] for _, v in vs]
    assert names == [["G", "B", "C", "E"], ["G", "A", "C", "E"], ["F", "A", "C", "E"], ["G", "A", "D", "E"]]
    assert DP.held_changes(vs) == [3, 3, 2, 2]          # never fewer than two common tones
    for i, (_, v) in enumerate(vs):                      # the rest move by a step at most
        nxt = vs[(i + 1) % 4][1]
        moved = sorted(set(v) - set(nxt)), sorted(set(nxt) - set(v))
        assert all(min(abs(a - b) for b in moved[1]) <= 2 for a in moved[0])
    assert all(53 <= p <= 64 for _, v in vs for p in v)   # F3..E4: warm, under the hook
    assert DP.deep_progression(9) == "Am9 | Am9 | Fmaj9 | Fmaj9 | Dm9 | Dm9 | Em11 | Em11"
    # another key moves with it
    assert [DP.FLATS[p % 12] for p in DP.deep_voicings(2)[0][1]] == ["C", "E", "F", "A"]


def test_chords_are_held_and_tied_never_re_struck_on_a_common_tone():
    ch = DP.deep_chords(9, 0, 32)
    assert all(n["length_beats"] >= 8 for n in ch)        # no stabs
    e4 = [n for n in ch if n["pitch"] == 64]
    assert len(e4) == 1 and e4[0]["length_beats"] == 32   # the E4 pedal sounds through the loop
    starts = {}
    for n in ch:                                         # a pitch never starts while it sounds
        for m in ch:
            if m is not n and m["pitch"] == n["pitch"]:
                assert m["start_beat"] >= n["start_beat"] + n["length_beats"] - 1e-6 or \
                    n["start_beat"] >= m["start_beat"] + m["length_beats"] - 1e-6
    leaving = [n for n in ch if (n["start_beat"] + n["length_beats"]) % 8 == DP.DEEP_TIE]
    assert leaving                                      # the voices that move overlap the next chord
    assert {p % 12 for n in ch for p in [n["pitch"]]} <= A_MINOR


def test_bass_is_legato_round_and_in_key():
    b = DP.deep_bass(9, 0, 64)
    assert {n["pitch"] % 12 for n in b} <= A_MINOR
    assert all(n["length_beats"] >= 0.45 for n in b)          # no plucks
    assert sum(n["length_beats"] for n in b) / 64 > 0.85       # sounding almost all the time
    assert all(abs(n["start_beat"] - round(n["start_beat"])) > 1e-6 for n in b)   # off the kick
    # the roots A F D E (written an octave up for Sub 3), one passing tone into each leap
    roots = [b[0]["pitch"]] + [n["pitch"] for n in b if n["start_beat"] % 8 == 0.5][1:4]
    assert [DP.FLATS[p % 12] for p in roots] == ["A", "F", "D", "E"]
    assert 41 <= min(n["pitch"] for n in b) and max(n["pitch"] for n in b) <= 52
    # overlap only into a new pitch: the same pitch is cut before it starts again
    for n, m in zip(b, b[1:]):
        end = n["start_beat"] + n["length_beats"]
        if m["pitch"] == n["pitch"]:
            assert end < m["start_beat"]
        else:
            assert end > m["start_beat"]


def test_legato_cuts_a_repeated_pitch_and_keeps_a_tie():
    out = DP.legato([{"pitch": 45, "start_beat": 0, "length_beats": 1.2, "velocity": 1},
                     {"pitch": 45, "start_beat": 1, "length_beats": 1.2, "velocity": 1},
                     {"pitch": 43, "start_beat": 2, "length_beats": 1, "velocity": 1}])
    assert [n["length_beats"] for n in out] == [0.98, 1.2, 1]


def test_hook_is_slow_stepwise_and_under_the_pad_lowpass():
    h = DP.deep_hook(9, 0, 32)
    names = [DP.FLATS[n["pitch"] % 12] + str(n["pitch"] // 12 - 1) for n in h]
    assert names == ["E4", "G4", "A4", "A4", "B4", "C5", "C5", "B4", "A4", "B4", "A4", "G4"]
    assert max(n["pitch"] for n in h) <= 72                       # C5, 523 Hz
    assert all(abs(a["pitch"] - b["pitch"]) <= 3 for a, b in zip(h, h[1:]))    # steps, no leaps
    assert sum(n["length_beats"] for n in h) >= 30                # held, not plinked
    assert len(h) == 12                                           # three notes per two bars


def test_build_deep_has_few_parts_no_chops_no_pitched_memo():
    r, calls = _build(memo_clip={"path": "/m.m4a", "start_s": 0.1, "end_s": 3.0, "align_s": 0.1})
    assert not r.get("errors"), r["errors"]
    made = [kw["name"] for t, kw in calls if t == "create_midi_track"]
    assert made == ["Drums", "Shaker", "Bass", "Chords", "Hook", "Riser"]
    assert r["parts"] == ["Drums", "Shaker", "Bass", "Chords", "Hook"]
    tools = [t for t, _ in calls]
    assert "render_memo_chops" not in tools and "render_vocal_chop" not in tools
    assert "insert_chords" not in tools                  # every chord voiced by hand
    clips = [kw for t, kw in calls if t == "import_audio_clip"]
    assert [c["name"] for c in clips] == ["Memo", "Memo Echo"] and all(c["target_lufs"] <= -22 for c in clips)
    eqs = {kw["track_id"]: kw["bands"] for t, kw in calls if t == "add_eq"}
    assert eqs["Memo"][1]["kind"] == "high_shelf" and eqs["Memo"][1]["gain_db"] <= -12
    presets = {kw["name"]: kw["preset"] for t, kw in calls if t == "create_midi_track"}
    assert presets["Bass"] == SG.preset_label("warm_bass", "Basses/Sub 3")
    assert presets["Chords"] == SG.preset_label("warm_pad", "Pads/MKS-70 Warm Pad")
    assert presets["Hook"] == SG.preset_label("warm_hook", "Leads/Owl")     # 2026-11-10: not the whistle
    assert presets["Drums"] == DK.DARK_KIT
    # no bell, mallet, pluck, Rhodes or FM anywhere
    bad = ("Bell", "Pluck", "Suitcase", "EP", "FM", "Mallet", "Steel", "Evilous")
    assert not any(b in p for p in presets.values() for b in bad)
    # the shaker plays 16ths on note 82, the hats offbeats
    sh = _notes(calls, "Shaker")
    assert {n["pitch"] for n in sh} == {82, 42}
    # the hook only in the drop's second half, the breakdown's end and drop 2
    hk = _notes(calls, "Hook")
    assert min(n["start_beat"] for n in hk) == DP.H_DROP + 32
    assert not [n for n in hk if DP.H_BUILD2 <= n["start_beat"] < DP.H_DROP2]
    # every pitched note in A minor
    for t in ("Bass", "Chords", "Hook"):
        assert {n["pitch"] % 12 for n in _notes(calls, t)} <= A_MINOR, t
    # a beat of silence before each drop on the music
    gl = {kw["track_id"]: kw["points"] for t, kw in calls if t == "write_automation" and kw.get("parameter") == "gain"}
    assert any(p["value"] == -40 for p in gl["Music"])
    assert r["mood"] == "deep" and r["vocal"] == "none" and r["held_per_change"] == [3, 3, 2, 2]


def test_build_deep_without_hook_or_memo():
    r, calls = _build(hook=False)
    made = [kw["name"] for t, kw in calls if t == "create_midi_track"]
    assert "Hook" not in made and r["parts"] == ["Drums", "Shaker", "Bass", "Chords"]
    assert not [t for t, kw in calls if t == "import_audio_clip"]
    assert not [kw for t, kw in calls if t == "create_bus" and kw["name"] == "Delay"]


def test_build_deep_needs_surge():
    r = DP.build_deep(_dark_fake([], surge=False), 9)
    assert "Surge XT" in r["error"]


def test_warm_roles_audition_order_and_limits():
    assert SG.ROLE_PATCHES["warm_bass"][0][0] == "Basses/Sub 3"
    assert SG.ROLE_PATCHES["warm_pad"][0][0] == "Pads/MKS-70 Warm Pad"
    assert SG.ROLE_PATCHES["warm_hook"][0][0] == "Leads/Owl"
    assert SG.ROLE_PATCHES["warm_hook"][1][0] == "Leads/Sine Lead"
    for role in ("warm_bass", "warm_pad", "warm_hook"):
        assert not any("Bell" in p or "Pluck" in p or "Suitcase" in p for p, _ in SG.ROLE_PATCHES[role])
    assert DP.WARM_LIMITS["sustain_db"] < 0 and DP.WARM_LIMITS["inharm"] < 0.1


@pytest.mark.parametrize("m,ok", [
    ({"sustain_db": -0.1, "inharm": 0.001, "centroid": 86}, True),          # Sub 3
    ({"sustain_db": -1.7, "inharm": 0.015, "centroid": 199}, True),         # MKS-70 Warm Pad
    ({"sustain_db": -10.8, "inharm": 0.0, "centroid": 267}, False),         # Soft Suitcase: struck
    ({"sustain_db": -23.6, "inharm": 0.0, "centroid": 290}, False),         # EP 1
    ({"sustain_db": -3.7, "inharm": 0.269, "centroid": 1528}, False),       # Fluff: inharmonic
])
def test_is_warm(m, ok):
    assert DP.is_warm(m)[0] is ok


def test_deep_balance_and_loudness_targets():
    assert critic.BALANCE["deep"]["pad"] > critic.BALANCE["dark"]["pad"]
    assert critic.LOUDNESS_TARGET["deep"] == -10.0


def test_memo_to_track_deep_roles_and_style():
    import importlib.util
    p = os.path.join(os.path.dirname(__file__), "..", "scripts", "memo_to_track.py")
    spec = importlib.util.spec_from_file_location("m2t_deep", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    roles = mod.auto_mix_roles({"mood": "deep", "parts": ["Drums", "Shaker", "Bass", "Chords", "Hook"]})
    assert roles == {"Drums": "kick", "Bass": "bass", "Chords": "pad", "Shaker": "tops", "Hook": "lead"}
    assert "Hook" not in mod.auto_mix_roles({"mood": "deep", "parts": ["Drums", "Bass", "Chords"]})


def test_track_from_idea_routes_deep(monkeypatch):
    import stem.tools.hum as TH
    import stem.deep as deepmod
    seen = {}

    def fake_build(execute, tonic, bpm=None, log=None, memo_clip=None, hook=True):
        seen.update(tonic=tonic, bpm=bpm, memo_clip=memo_clip)
        return {"structure": "hit", "mood": "deep", "end_beat": 304}
    monkeypatch.setattr(deepmod, "build_deep", fake_build)
    a = TH.TrackFromIdeaArgs(groove_path="/g.m4a", structure="hit", mood="deep")
    assert a.mood == "deep"


def test_reverb_low_cut_in_dragonflys_range():
    """Live 2026-11-09: Dragonfly Room's Low Cut runs 0-200 Hz; 250 was refused
    and the whole command stopped on the error."""
    r, calls = _build()
    lc = [kw["value"] for t, kw in calls if t == "set_plugin_parameter" and kw["parameter"] == "Low Cut"]
    assert lc and all(0 <= v <= 200 for v in lc)
