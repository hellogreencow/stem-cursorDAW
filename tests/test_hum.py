"""Hum to track (2026-11-04): vocal percussion and melody transcription
against synthetic memos with ground truth, import_audio_clip on the
MockBridge, and track_from_idea's sung-groove path (the tool calls it
makes). Live numbers on Oli's own memo are in LIVE_ARDOUR.md."""
import json

import numpy as np
import pytest
from scipy.signal import resample_poly

from stem import ideas
from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.ears import hum as H
from stem.ears import synth_hum as Y
from stem.tools import registry
import stem.tools.hum as TH


@pytest.fixture(autouse=True)
def _voice_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("STEM_VOICE_DIR", str(tmp_path / "voices"))


def _down(y):
    return resample_poly(y, 1, 2)        # the synth's 44.1 kHz -> hum.SR


# ------------------------------------------------------------ accuracy

@pytest.mark.parametrize("seed", [3, 4, 5])
def test_vocal_percussion_onsets_classes_and_tempo(seed):
    y, truth = Y.vocal_perc(seed=seed)
    hits = H.transcribe_vocal_perc(_down(y))
    pairs, p, r, f1 = H.match_onsets([t[0] for t in truth], [h["start"] for h in hits], 0.05)
    assert f1 >= 0.95
    cls = np.mean([truth[i][1] == hits[j]["part"] for i, j in pairs])
    assert cls >= 0.9
    assert abs(H.vocal_perc_tempo(hits) - 95.0) <= 1.5


def test_sung_pons_keep_their_pitch_when_steady():
    y, truth = Y.vocal_perc(seed=4)
    hits = H.transcribe_vocal_perc(_down(y))
    pairs, *_ = H.match_onsets([t[0] for t in truth], [h["start"] for h in hits], 0.05)
    pitched = [(truth[i][2], hits[j]["pitch"]) for i, j in pairs if truth[i][2] is not None]
    found = [(a, b) for a, b in pitched if b is not None]
    assert len(found) >= 0.75 * len(pitched)
    assert all(a == b for a, b in found)          # never a wrong pitch, at worst none


def test_unpitched_pons_get_no_pitch():
    y, truth = Y.vocal_perc(seed=3, pitched=False)
    hits = H.transcribe_vocal_perc(_down(y))
    assert all(h["pitch"] is None for h in hits)


def test_hummed_melody_onsets_and_pitches():
    y, truth = Y.hum()
    raw = H.transcribe_melody(_down(y))
    pairs, p, r, f1 = H.match_onsets([t[0] for t in truth], [n["start"] for n in raw], 0.05)
    assert f1 >= 0.9
    assert np.mean([truth[i][2] == raw[j]["pitch"] for i, j in pairs]) >= 0.9


def test_beatbox_onsets_and_parts():
    y, truth = Y.beatbox()
    hits = H.transcribe_beatbox(_down(y))
    pairs, p, r, f1 = H.match_onsets([t[0] for t in truth], [h["start"] for h in hits], 0.05)
    assert f1 >= 0.9
    assert np.mean([truth[i][1] == hits[j]["part"] for i, j in pairs]) >= 0.9


def test_analyze_vocal_mode_quantizes_to_the_grid(tmp_path):
    y, truth = Y.vocal_perc(seed=4)
    path = Y.write(str(tmp_path / "memo.m4a"), y)
    a = H.analyze(path, "vocal")
    assert a["mode"] == "vocal" and abs(a["tempo"]["bpm"] - 95) <= 1.5
    assert a["counts"]["cha"] + a["counts"]["pon"] == len(a["drums"])
    beats = [d["beat"] for d in a["drums"]]
    assert beats[0] == 0 and all(abs(b * 4 - round(b * 4)) < 1e-9 for b in beats)
    want = [b for b, _, _ in Y.VOCAL]
    assert sum(1 for b in beats if b in want) >= 0.9 * len(want)


# ------------------------------------------------------------ the motif

def test_brightness_motif_uses_sung_pitch_else_brightness_rank():
    hits = [{"part": "pon", "centroid_hz": 300, "pitch": None},
            {"part": "cha", "centroid_hz": 3000, "pitch": None},
            {"part": "pon", "centroid_hz": 900, "pitch": None},
            {"part": "pon", "centroid_hz": 500, "pitch": 50}]
    m = H.brightness_motif(hits, tonic_pc=5, scale="minor", base=48)
    assert len(m) == 3                    # one note per pon
    assert m[0] == 53                     # the darkest pon: the tonic (F3)
    assert m[1] == 48 + (5 + 10) % 12     # the brightest: the pentatonic's top (Eb)
    assert m[2] == 50                     # a steady sung pitch wins
    assert all(48 <= p < 60 for p in m)


def test_groove_hook_takes_the_pons_with_lengths_to_the_next():
    groove = [{"beat": 0, "part": "pon", "velocity": 90}, {"beat": 0.5, "part": "cha"},
              {"beat": 1, "part": "pon", "velocity": 100}, {"beat": 3, "part": "pon"}]
    h = ideas.groove_hook(groove, [53, 56, 58])
    assert [n["beat"] for n in h] == [0, 1, 3]
    assert [n["pitch"] for n in h] == [53, 56, 58]
    assert h[0]["length"] == 0.75 and h[1]["length"] == 0.75 and h[0]["velocity"] == 90


# ------------------------------------------------------------ import_audio_clip

def _ctx(bpm=121):
    ctx = ToolContext(bridge=MockBridge())
    registry.execute("set_tempo", {"bpm": bpm}, ctx)
    return ctx


def test_import_audio_clip_stretches_aligns_and_matches_loudness(tmp_path):
    y, truth = Y.vocal_perc(seed=4)
    path = Y.write(str(tmp_path / "memo.wav"), y)
    ctx = _ctx(121)
    first = truth[0][0]
    r = registry.execute("import_audio_clip", {"path": path, "start_s": first - 0.2, "align_s": first,
                                               "source_bpm": 95, "beat": 4, "target_lufs": -18,
                                               "name": "Memo"}, ctx)
    assert not r.get("error"), r
    assert r["stretch"] == pytest.approx(121 / 95, abs=1e-3)
    # the aligned moment lands on beat 4: position + lead == 4 beats
    assert r["position_seconds"] + 0.2 / (121 / 95) == pytest.approx(4 * 60 / 121, abs=1e-3)
    want = (len(y) / 44100 - (first - 0.2)) / (121 / 95)
    assert r["seconds"] == pytest.approx(want, abs=0.1)
    assert -19.5 <= r["lufs"] <= -17.5
    assert r["track_id"] and r["file"].endswith("Memo.wav") and r.get("action_id")


def test_import_audio_clip_refuses_bad_input(tmp_path):
    ctx = _ctx()
    assert "no such file" in registry.execute("import_audio_clip", {"path": str(tmp_path / "x.wav")}, ctx)["error"]
    y, _ = Y.vocal_perc(seed=4)
    path = Y.write(str(tmp_path / "m.wav"), y)
    r = registry.execute("import_audio_clip", {"path": path, "start_s": 0, "align_s": 1.0, "beat": 0}, ctx)
    assert "before the session" in r["error"]
    r = registry.execute("import_audio_clip", {"path": path, "start_s": 2, "end_s": 1}, ctx)
    assert "after start_s" in r["error"]


# ------------------------------------------------------------ track_from_idea (sung groove)

def _fake(calls):
    def ex(tool, **kw):
        calls.append((tool, kw))
        if tool == "get_style_guide":
            return {"instruments": {k: {"instrument_id": "x", "preset": "p"}
                                    for k in ("drums", "bass", "mallet", "pad", "riser")}}
        return {"action_id": f"a{len(calls)}", "track_id": kw.get("name")}
    return ex


@pytest.fixture
def groove_memo(tmp_path):
    y, truth = Y.vocal_perc(seed=4, pitched=False)
    return Y.write(str(tmp_path / "groove.m4a"), y)


def test_track_from_idea_builds_around_a_sung_groove(monkeypatch, groove_memo):
    calls = []
    monkeypatch.setattr(TH, "_x", lambda ctx: _fake(calls))
    r = registry.execute("track_from_idea", {"groove_path": groove_memo}, _ctx())
    assert not r.get("error") and not r["errors"], r
    assert r["key"] == "F minor" and r["groove"]["motif_from"] == "brightness of each pon"
    names = [kw["name"] for t, kw in calls if t == "create_midi_track"]
    assert "Beatbox" in names
    bb = [kw for t, kw in calls if t == "insert_midi_notes" and kw["track_id"] == "Beatbox"][0]["notes"]
    assert {n["pitch"] for n in bb} == {82, 64}               # shaker + djembe bass
    assert min(n["start_beat"] for n in bb) == 16             # after the memo's own intro
    chant = [kw for t, kw in calls if t == "render_vocal_chop"]
    assert len(chant) == 3 and set(chant[0]["text"].split()) == {"cha", "pon"}
    clips = [kw for t, kw in calls if t == "import_audio_clip"]
    assert [c["name"] for c in clips] == ["Memo", "Memo Echo"]
    assert clips[0]["beat"] == 0 and clips[1]["beat"] == ideas.BREAK + 16
    assert clips[0]["source_bpm"] == r["groove"]["tempo"]["bpm"]
    assert clips[1]["target_lufs"] < clips[0]["target_lufs"]
    hook = [kw for t, kw in calls if t == "insert_midi_notes" and kw["track_id"] == "Hook"][0]["notes"]
    pons = r["groove"]["counts"]["pon"]
    assert len({n["pitch"] for n in hook}) >= 2 and pons >= 5
    sends = [kw for t, kw in calls if t == "add_send" and "Memo" in kw["tracks"]]
    assert sends and r["memo_tracks"] == ["Memo", "Memo Echo"]
    assert r["undo"]["available"]


def test_track_from_idea_without_memo_audio(monkeypatch, groove_memo):
    calls = []
    monkeypatch.setattr(TH, "_x", lambda ctx: _fake(calls))
    r = registry.execute("track_from_idea", {"groove_path": groove_memo, "use_memo_audio": False,
                                             "key": "G", "scale": "minor"}, _ctx())
    assert r["key"] == "G minor" and r["progression"].startswith("Gm9")
    assert not [t for t, _ in calls if t == "import_audio_clip"]


def test_track_from_idea_needs_a_memo(tmp_path):
    r = registry.execute("track_from_idea", {}, _ctx())
    assert "hum_path" in r["error"]
    r = registry.execute("track_from_idea", {"groove_path": str(tmp_path / "nope.m4a")}, _ctx())
    assert "no such file" in r["error"]


def test_import_hum_writes_a_vocal_groove_track(groove_memo):
    ctx = _ctx()
    r = registry.execute("import_hum", {"path": groove_memo, "mode": "vocal"}, ctx)
    assert not r.get("error"), r
    assert r["track_id"] and r["notes_written"] == len(r["drums"])
    assert set(r["counts"]) == {"cha", "pon"}
