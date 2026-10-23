"""Vocoder robot lead (2026-10-22): render_robot_voice and add_vocoder.

Live on 8.12 and 9.8 (LIVE_ARDOUR.md "Vocoder"): Calf Vocoder's modulator
pins are not side-chain-flagged, so Ardour leaves them on silence; the
bridge adds a side-chain input, maps both modulator pins to it and moves
the voice track's outputs onto it. These tests pin the Python side on the
mock and the voice renderer itself.
"""
import os

import numpy as np
import pytest

from stem import voice
from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.tools import registry
from stem.tools.vocoder import BANDS


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("STEM_VOICE_DIR", str(tmp_path / "voices"))
    return ToolContext(bridge=MockBridge())


def run(ctx, tool, **args):
    r = registry.execute(tool, args, ctx)
    assert not (isinstance(r, dict) and r.get("error")), r
    return r


def lead(ctx, onsets=(16, 17, 18, 19.5), pitch=57):
    tid = run(ctx, "create_midi_track", name="Carrier")["track_id"]
    run(ctx, "insert_midi_notes", track_id=tid,
        notes=[{"pitch": pitch, "start_beat": b, "length_beats": 0.75} for b in onsets])
    return tid


# ------------------------------------------------------------ the voice

def test_syllables_split_on_spaces_and_hyphens():
    assert voice.split_syllables("Feel the mu-sic!") == ["feel", "the", "mu", "sic"]


def test_parse_syllable_onset_vowel_coda():
    assert voice.parse_syllable("stem") == (["s", "t"], "e", ["m"])
    assert voice.parse_syllable("groove") == (["g", "r"], "u", ["v"])
    assert voice.parse_syllable("sky")[1] == "i"


def _band_db(x, lo, hi):
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    f = np.fft.rfftfreq(len(x), 1 / voice.SR)
    return 10 * np.log10(spec[(f >= lo) & (f < hi)].sum() + 1e-20)


def test_vowels_put_energy_at_their_formants():
    rng = np.random.default_rng(0)
    ee, _ = voice.render_syllable("ee", 0.3, rng)
    ah, _ = voice.render_syllable("a", 0.3, rng)
    # "ee": low F1, high F2 (2.3 kHz); "ah": F1 730 Hz, F2 1.1 kHz
    assert _band_db(ee, 2000, 2600) - _band_db(ee, 600, 900) > 6
    assert _band_db(ah, 600, 900) - _band_db(ah, 2000, 2600) > 6


def test_fricatives_are_high_noise_and_silence_between_syllables():
    a = voice.render_voice(["sa", "sa"], [0.0, 0.5], [0.25, 0.25])
    hiss = a[: int(0.03 * voice.SR)]
    assert _band_db(hiss, 4000, 10000) - _band_db(hiss, 100, 1500) > 10
    gap = a[int(0.3 * voice.SR): int(0.48 * voice.SR)]
    assert np.max(np.abs(gap)) < 1e-6
    assert 0.6 < np.max(np.abs(a)) <= 0.71


def test_write_wav_is_mono_24_bit(tmp_path):
    import wave
    p = voice.write_wav(str(tmp_path / "v.wav"), voice.render_voice(["oh"], [0], [0.2]))
    with wave.open(p) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 3, 48000)
        assert w.getnframes() == int(0.3 * 48000) + 1


def test_plan_follows_notes_and_reuses_last_syllable():
    plan = voice.plan_syllables(["a", "b"], 0, notes=[(4, 1.0), (2, 0.5), (6, 1.0)])
    assert [(s, b) for s, b, _ in plan] == [("a", 2), ("b", 4), ("b", 6)]
    assert plan[0][2] == pytest.approx(0.45)


# ------------------------------------------------------------ the tools

def test_render_robot_voice_follows_the_lead_notes(ctx):
    tid = lead(ctx)
    r = run(ctx, "render_robot_voice", text="feel the mu-sic", follow_track=tid)
    assert [s["text"] for s in r["syllables"]] == ["feel", "the", "mu", "sic"]
    assert [s["beat"] for s in r["syllables"]] == [16, 17, 18, 19.5]
    assert r["starts_at_beat"] == 16 and r["track_id"]
    assert os.path.isfile(r["file"]) and r["file"].endswith("/Robot Voice.wav")
    # imported where the first syllable is: beat 16 at 120 bpm = 8 s
    assert ctx.bridge.audio[r["track_id"]] == [(r["file"], 8.0)]


def test_render_robot_voice_says_when_syllables_and_notes_do_not_match(ctx):
    tid = lead(ctx, onsets=(0, 1))
    r = run(ctx, "render_robot_voice", text="one two three", follow_track=tid)
    assert "1 syllable(s) left over" in r["note"]
    r = run(ctx, "render_robot_voice", text="hey", follow_track=tid, name="Voice")
    assert "reuse the last syllable 'hey'" in r["note"]
    assert r["file"].endswith("Voice.wav")


def test_render_robot_voice_without_notes_is_an_error(ctx):
    tid = lead(ctx, onsets=(0,))
    r = registry.execute("render_robot_voice", {"text": "hi", "follow_track": tid,
                                                "start_beat": 8}, ctx)
    assert "has no notes from beat 8" in r["error"]


def test_render_robot_voice_by_rhythm(ctx):
    r = run(ctx, "render_robot_voice", text="ro-bot rock", start_beat=4, rhythm=[0.5, 1])
    assert [(s["beat"], s["beats"]) for s in r["syllables"]] == [(4, 0.45), (4.5, 0.9), (5.5, 0.45)]


def test_add_vocoder_routes_the_voice_into_the_sidechain_and_sets_the_character(ctx):
    tid = lead(ctx)
    v = run(ctx, "render_robot_voice", text="feel the mu-sic", follow_track=tid)["track_id"]
    r = run(ctx, "add_vocoder", track_id=tid, modulator_id=v)
    assert r["plugin"]["name"] == "Calf Vocoder"
    assert r["modulator_fed_before"] == ["Master"]
    assert r["modulator_feeds"] == [f"SC {tid}/Calf Vocoder 1"]
    assert r["settings"]["Bands"] == BANDS[24] == 3
    assert r["settings"]["Attack"] == 3.0 and r["settings"]["High-Q"] == 1.0
    assert r["settings"]["Out"] == 0.35 and "warning" not in r
    p = ctx.bridge.get_plugins(tid, plugin="Calf Vocoder")["plugins"][0]
    vals = {x["name"]: x["value"] for x in p["parameters"]}
    assert vals["Bands"] == 3 and vals["Release"] == 35.0
    # one undo takes the vocoder and its settings away and gives the voice its output back
    u = run(ctx, "undo")
    assert u["undone"]
    assert ctx.bridge.get_plugins(tid)["plugins"] == []
    assert ctx.bridge._routes()[v].output in (None, ["Master"])


def test_add_vocoder_band_override_and_blend(ctx):
    tid = lead(ctx)
    v = run(ctx, "render_robot_voice", text="hey", follow_track=tid)["track_id"]
    r = run(ctx, "add_vocoder", track_id=tid, modulator_id=v, character="choir", bands=32,
            carrier_blend=0.4)
    assert r["bands"] == 32 and r["settings"]["Bands"] == 4
    assert r["settings"]["Carrier"] == 0.2 and r["settings"]["Release"] == 180.0


@pytest.mark.parametrize("bad,msg", [({"modulator_id": "nope"}, "no such modulator"),
                                     ({"modulator_id": "SAME"}, "must be different"),
                                     ({"modulator_id": "Master"}, "Master")])
def test_add_vocoder_refusals_leave_nothing_behind(ctx, bad, msg):
    tid = lead(ctx)
    mod = tid if bad["modulator_id"] == "SAME" else bad["modulator_id"]
    r = registry.execute("add_vocoder", {"track_id": tid, "modulator_id": mod}, ctx)
    assert msg in r["error"]
    assert ctx.bridge.get_plugins(tid)["plugins"] == []


def test_add_vocoder_warns_when_the_carrier_sits_too_high(ctx):
    tid = run(ctx, "create_midi_track", name="Carrier")["track_id"]
    run(ctx, "insert_midi_notes", track_id=tid,
        notes=[{"pitch": 76, "start_beat": b, "length_beats": 0.5} for b in range(4)])
    v = run(ctx, "render_robot_voice", text="ro-bot rock", follow_track=tid)["track_id"]
    r = run(ctx, "add_vocoder", track_id=tid, modulator_id=v)
    assert "an octave lower" in r["warning"] and "76" in r["warning"]


# --------------------------------- asking twice / after a reopen (2026-10-23)

def test_add_vocoder_again_is_a_noop_with_no_undo_step(ctx):
    tid = lead(ctx)
    v = run(ctx, "render_robot_voice", text="feel the mu-sic", follow_track=tid)["track_id"]
    run(ctx, "add_vocoder", track_id=tid, modulator_id=v, character="talkbox")
    r = run(ctx, "add_vocoder", track_id=tid, modulator_id=v)
    assert r["already_wired"] and r["actions"] == [] and "nothing changed" in r["note"]
    assert r["undo"]["available"] is False
    names = [p["name"] for p in ctx.bridge.get_plugins(tid)["plugins"]]
    assert names.count("Calf Vocoder") == 1
    # the talkbox settings were kept (not reset to robot)
    p = ctx.bridge.get_plugins(tid, plugin="Calf Vocoder")["plugins"][0]
    from stem.tools.vocoder import CHARACTERS
    assert {x["name"]: x["value"] for x in p["parameters"]}["Out"] == CHARACTERS["talkbox"]["Out"] != 0.35
    run(ctx, "undo")
    assert ctx.bridge.get_plugins(tid)["plugins"] == []


def test_add_vocoder_repairs_a_voice_sent_to_a_bus(ctx):
    tid = lead(ctx)
    v = run(ctx, "render_robot_voice", text="feel the mu-sic", follow_track=tid)["track_id"]
    run(ctx, "add_vocoder", track_id=tid, modulator_id=v)
    run(ctx, "create_bus", name="Music", tracks=[v])
    r = run(ctx, "add_vocoder", track_id=tid, modulator_id=v)
    assert r["repaired"] == [f"{v} reconnected to the side-chain", f"{v} taken off Music"]
    assert ctx.bridge._routes()[v].output == [f"SC {tid}/Calf Vocoder 1"]
    assert len(r["actions"]) == 1 and "repaired" in r["note"]
    run(ctx, "undo")
    assert ctx.bridge._routes()[v].output == ["Music"]


def test_add_vocoder_refuses_a_second_voice_on_the_same_carrier(ctx):
    tid = lead(ctx)
    v = run(ctx, "render_robot_voice", text="feel the mu-sic", follow_track=tid)["track_id"]
    run(ctx, "add_vocoder", track_id=tid, modulator_id=v)
    w = run(ctx, "render_robot_voice", text="ro-bot", follow_track=tid, name="Voice B")["track_id"]
    r = registry.execute("add_vocoder", {"track_id": tid, "modulator_id": w}, ctx)
    assert f"fed by {v}" in r["error"]
    assert ctx.bridge._routes()[v].output == [f"SC {tid}/Calf Vocoder 1"]
