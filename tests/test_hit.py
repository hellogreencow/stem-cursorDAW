"""structure="hit" (2026-11-04): track_from_idea as a song, not a drum
circle: at most three drum parts at once, a call-and-answer lead on the
rhythm of your pons, i-VI-III-VII chords, a melodic pumped bass, Stem
singing a short phrase, the drop at 0:40. Mock bridge only."""
import pytest

from stem import ideas
from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.ears import synth_hum as Y
from stem.tools import registry
import stem.tools.hum as TH

GROOVE = [(0.0, "pon"), (0.5, "pon"), (1.0, "cha"), (1.25, "cha"), (1.5, "cha"), (1.75, "pon"),
          (2.25, "cha"), (2.75, "cha"), (3.0, "pon"), (3.5, "pon"), (4.0, "pon"), (4.75, "pon"),
          (5.0, "cha"), (6.75, "pon"), (8.0, "pon"), (12.0, "pon")]
G = [{"beat": b, "part": p} for b, p in GROOVE]


def _fake(calls, missing=()):
    def ex(tool, **kw):
        calls.append((tool, kw))
        if tool == "get_style_guide":
            return {"instruments": {k: {"instrument_id": "x:" + k, "preset": "p"}
                                    for k in ("drums", "bass", "mallet", "pad", "riser", "lead", "stabs",
                                              "keys", "noise") if k not in missing},
                    "sound_setup": {"lead": {"Cutoff": 700, "Resonance": 2.2}}}
        return {"action_id": f"a{len(calls)}", "track_id": kw.get("name")}
    return ex


def _notes(calls, track):
    out = []
    for t, kw in calls:
        if t == "insert_midi_notes" and kw["track_id"] == track:
            out += kw["notes"]
    return out


def test_hook_rhythm_is_the_first_bar_of_pons_then_a_landing_note():
    assert ideas.hook_rhythm(G) == [0.0, 0.5, 1.75, 3.0, 3.5, 4.0]
    # too few pons in bar one: falls back to a stock rhythm, never empty
    assert ideas.hook_rhythm([{"beat": 0, "part": "pon"}, {"beat": 1, "part": "cha"}])[-1] == 4.0
    hum = [{"beat": 2.0 + b, "length": 0.5, "pitch": 60} for b in (0, 1, 1.5, 3)]
    assert ideas.hook_rhythm(None, hum) == [0.0, 1.0, 1.5, 3.0, 4.0]


def test_hit_hook_calls_and_answers_in_key():
    hk = ideas.hit_hook([0.0, 0.5, 1.75, 3.0, 3.5, 4.0], 5, "minor")
    assert len(hk) == 12
    call, answer = hk[:6], hk[6:]
    assert [n["beat"] - 8 for n in answer] == [n["beat"] for n in call]     # same rhythm, two bars later
    fm = {5, 7, 8, 10, 0, 1, 3}
    assert all(n["pitch"] % 12 in fm for n in hk)
    assert call[-1]["pitch"] % 12 == 5 and call[-1]["length"] >= 2         # the call lands on F
    assert answer[-1]["pitch"] != call[-1]["pitch"]                          # the answer goes elsewhere
    assert all(60 <= n["pitch"] <= 79 for n in hk)                           # a bright lead register


def test_hit_progression_and_bass():
    assert ideas.hit_progression(5, "minor") == "Fm7 | Dbmaj7 | Abmaj7 | Eb"
    assert ideas.hit_progression(0, "major") == "Cmaj7 | Am7 | Fmaj7 | G"
    b = ideas.hit_bass(5, "minor", 80, 96)
    assert all(n["start_beat"] % 1 != 0 for n in b)                         # never on the kick's beats
    assert {n["pitch"] % 12 for n in b if n["start_beat"] % 4 == 0.5} == {5, 1, 8, 3}
    assert all(29 <= n["pitch"] <= 56 for n in b)


def test_build_hit_shape(monkeypatch):
    calls = []
    clip = {"path": "m.m4a", "start_s": 0.1, "end_s": 7.9, "align_s": 0.1, "source_bpm": 94.75}
    r = ideas.build_hit(_fake(calls), None, 5, "minor", groove=G, bpm=121, memo_clip=clip)
    assert not r["errors"] and r["structure"] == "hit"
    sec = {s["name"]: s for s in r["sections"]}
    assert sec["Drop"]["beat"] == 80 and float(sec["Drop"]["time"].replace(":", ".").split(".")[1]) < 45
    assert sec["Drop 2"]["beat"] > sec["Build 2"]["beat"] > sec["Breakdown"]["beat"]
    # at most three drum parts sound at once, and the drop has kick, clap, groove and hats
    drum_tracks = ["Drums", "Beatbox", "Hats"]
    for beat in range(0, 304, 2):
        on = [t for t in drum_tracks if any(beat <= n["start_beat"] < beat + 2 for n in _notes(calls, t))]
        assert len(on) <= 3
    drop = [n for n in _notes(calls, "Drums") if 80 <= n["start_beat"] < 144]
    assert sum(n["pitch"] == 36 for n in drop) == 64                         # four on the floor
    assert {n["start_beat"] % 2 for n in drop if n["pitch"] == 39} == {1.0}  # clap on 2 and 4
    assert not [n for n in _notes(calls, "Hats") if n["start_beat"] < 80]
    # the lead plays the hook in the drops; the extra layer only in the final drop
    lead = _notes(calls, "Lead")
    assert [n for n in lead if 80 <= n["start_beat"] < 96]
    hi = _notes(calls, "Lead Hi")
    assert hi and min(n["start_beat"] for n in hi) >= 208
    # chords: stabs in both drops, keys in the verse
    stabs = [kw for t, kw in calls if t == "insert_chords" and kw["track_id"] == "Stabs"]
    assert [s["start_beat"] for s in stabs] == [80, 208] and stabs[0]["chords"] == r["progression"]
    # the vocal sings the phrase, doubled in the drops
    v = {kw["name"]: kw for t, kw in calls if t == "render_vocal_chop"}
    assert {"Vocal", "Vocal Double", "Vocal Drop 2"} <= set(v)
    assert v["Vocal"]["text"] == "come a-live" and len(v["Vocal"]["notes"]) == 4 * 6
    assert all(a["pitch"] - b["pitch"] == 12 for a, b in zip(v["Vocal"]["notes"], v["Vocal Double"]["notes"]))
    # pump, memo, gap, drive
    pumps = [kw for t, kw in calls if t == "add_sidechain_pump"]
    assert {p["track_id"] for p in pumps} == {"Bass", "Music"} and all(p["kick_track_id"] == "Drums" for p in pumps)
    assert [kw["name"] for t, kw in calls if t == "import_audio_clip"] == ["Memo", "Memo Echo"]
    drive = [kw for t, kw in calls if t == "write_automation" and kw.get("plugin_parameter") == "Input Gain"][0]
    at = {p["beat"]: p["value"] for p in drive["points"]}
    assert at[80] - at[0] >= 8
    gap = [kw for t, kw in calls if t == "write_automation" and kw["track_id"] == "Music"][0]["points"]
    assert {"beat": 79.5, "value": -40} in gap
    # a gain-automated track never also gets a fixed gain (the bridge refuses that)
    lanes = {kw["track_id"] for t, kw in calls if t == "write_automation" and kw.get("parameter") == "gain"}
    fixed = {kw["track_id"] for t, kw in calls if t == "set_track_gain"}
    assert not lanes & fixed and "Riser" not in fixed
    bass_lane = [kw for t, kw in calls if t == "write_automation" and kw["track_id"] == "Bass"][0]["points"]
    assert bass_lane[0]["value"] == -2 and {"beat": 80, "value": -2} in bass_lane
    # every call is valid against the real tool schemas
    for t, kw in calls:
        registry.get(t).schema(**kw)


def test_build_hit_reports_missing_instruments():
    calls = []
    r = ideas.build_hit(_fake(calls, missing=("bass",)), None, 5, "minor", groove=G)
    assert "bass" in r["error"]


@pytest.fixture
def groove_memo(tmp_path):
    y, truth = Y.vocal_perc(seed=4, pitched=False)
    return Y.write(str(tmp_path / "groove.m4a"), y)


def test_track_from_idea_structure_hit(monkeypatch, groove_memo):
    calls = []
    monkeypatch.setattr(TH, "_x", lambda ctx: _fake(calls))
    r = registry.execute("track_from_idea", {"groove_path": groove_memo, "structure": "hit",
                                             "phrase": "hold on", "vocal": "robot"},
                         ToolContext(bridge=MockBridge()))
    assert not r.get("error") and not r["errors"], r
    assert r["structure"] == "hit" and r["progression"] == "Fm7 | Dbmaj7 | Abmaj7 | Eb"
    assert {kw["text"] for t, kw in calls if t == "render_vocal_chop"} == {"hold on"}
    assert r["undo"]["available"]
    # the default stays the groove-first track
    calls.clear()
    r = registry.execute("track_from_idea", {"groove_path": groove_memo}, ToolContext(bridge=MockBridge()))
    assert "Hook" in [kw["name"] for t, kw in calls if t == "create_midi_track"]


def test_hit_balance_puts_lead_and_vocal_on_top():
    from stem.ears import critic as C
    assert C.style_key("hit") == "hit"
    b, a = C.BALANCE["hit"], C.BALANCE["afro_house"]
    assert b["lead"] > b["keys"] and b["vocal"] > b["pad"]
    assert b["lead"] - a["lead"] >= 3 and b["vocal"] - a["vocal"] >= 3
    assert C.LOUDNESS_TARGET["hit"] > C.LOUDNESS_TARGET["afro_house"]


def test_memo_to_track_passes_structure_and_phrase(monkeypatch, tmp_path):
    import importlib.util, sys, os
    spec = importlib.util.spec_from_file_location(
        "memo_to_track", os.path.join(os.path.dirname(__file__), "..", "scripts", "memo_to_track.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    src = open(spec.origin).read()
    assert '"--structure"' in src and 'kw["structure"] = "hit"' in src and '{"dark": "dark", "deep": "deep"}.get(r.get("mood"), "hit")' in src
