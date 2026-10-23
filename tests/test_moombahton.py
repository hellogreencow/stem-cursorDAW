"""Moombahton / Diplo-style drops (2026-10-23): dembow grooves with tom
fills, the 808 glide bassline, the moombahton kit (tuned toms and a
synthesized air horn), pitched vocal chops and the style guide entry.

Against the Python MockBridge and the pure renderers; the live render on
stock Ardour 9.8 is in LIVE_ARDOUR.md ("Moombahton").
"""
import os
import wave

import numpy as np
import pytest

from stem import kits, sounds, styles, voice
from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.theory import basslines, chords, grooves
from stem.tools import registry


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("STEM_VOICE_DIR", str(tmp_path / "voices"))
    return ToolContext(bridge=MockBridge(tempo=104.0))


def run(c, tool, **kw):
    r = registry.execute(tool, kw, c)
    assert not (isinstance(r, dict) and r.get("error")), r
    return r


def track(c, name="T"):
    return run(c, "create_midi_track", name=name)["track_id"]


def _steps(notes, pitch, bar=0):
    return sorted(round((n["start_beat"] - bar * 4) * 4) for n in notes
                  if n["pitch"] == pitch and bar * 4 <= n["start_beat"] < bar * 4 + 4)


# ------------------------------------------------------------------ grooves

def test_moombahton_is_four_on_the_floor_under_the_dembow():
    g = grooves.groove_notes("moombahton", bars=1, phrasing=False)
    n = g["notes"]
    assert _steps(n, 36) == [0, 4, 8, 12]
    assert _steps(n, 38) == [3, 6, 11, 14]          # boom-ch-boom-chick, twice
    assert _steps(n, 39) == [4, 12]                 # big clap on 2 and 4
    assert len(_steps(n, 82)) == 16                 # straight shaker 16ths
    assert g["swing"] == 51


def test_dembow_snare_is_the_reggaeton_pattern():
    n = grooves.groove_notes("dembow", bars=2)["notes"]
    for bar in (0, 1):
        assert _steps(n, 38, bar) == [3, 6, 11, 14]
        assert _steps(n, 36, bar) == [0, 4, 8, 12]


def test_moombahton_phrase_turns_and_fills_on_the_toms():
    n = grooves.groove_notes("moombahton", bars=8, seed=3)["notes"]
    toms = {grooves.DRUMS[t] for t in ("tom_lo", "tom_mid", "tom_hi")}
    # bar 4 (index 3): a tom pickup on the last two 16ths
    assert _steps(n, grooves.DRUMS["tom_mid"], 3) == [14]
    assert _steps(n, grooves.DRUMS["tom_lo"], 3) == [15]
    # bar 8: the toms roll down over beats 3-4, the kick keeps going
    fill = [s for p in toms for s in _steps(n, p, 7)]
    assert sorted(fill) == [8, 10, 11, 12, 13, 14, 15]
    assert _steps(n, 36, 7) == [0, 4, 8, 12]
    assert _steps(n, 39, 7) == [4]                  # the clap gives way to the toms
    # plain bars have no tom fill
    assert not [s for p in toms for s in _steps(n, p, 0)]


def test_house_styles_keep_their_old_fill():
    n = grooves.groove_notes("deep_house", bars=8, seed=1)["notes"]
    assert _steps(n, 39, 7) == [12, 14, 15]         # PHRASE_FILL_LAST claps
    assert not any(n_["pitch"] in (41, 45, 47, 50) for n_ in n)


def test_moombahton_break_is_half_time():
    n = grooves.groove_notes("moombahton_break", bars=1, phrasing=False)["notes"]
    assert _steps(n, 36) == [0] and _steps(n, 39) == [8]


def test_insert_drum_pattern_knows_the_new_styles(ctx):
    t = track(ctx, "Drums")
    r = run(ctx, "insert_drum_pattern", track_id=t, style="moombahton", bars=8)
    assert "tom_lo" in r["lanes"] and "fill in bar 8" in r["phrasing"]
    assert "dembow" in r["about"]


# ------------------------------------------------------------------ the 808

def test_808_glide_holds_glide_notes_into_the_next_note():
    prog = chords.parse_progression("Gm | Eb", 4)
    ev = basslines.bass_events(prog, style="808_glide", octave=1)
    glides = [e for e in ev if "glides_to" in e]
    assert glides
    for e in glides:
        nxt = min((x for x in ev if x["start_beat"] > e["start_beat"]), key=lambda x: x["start_beat"])
        assert e["start_beat"] + e["length_beats"] == pytest.approx(
            nxt["start_beat"] + basslines.GLIDE_OVERLAP)
        assert e["glides_to"] == nxt["pitch"] != e["pitch"]
    # bar 1 slides up to the octave on beat 3: G1 (31) -> G2 (43)
    assert any(e["pitch"] == 31 and e["glides_to"] == 43 for e in glides)
    # the second bar's last note slides past the chord's end: the line's
    # last note has nothing to slide into, so it keeps its own length
    last = ev[-1]
    assert "glides_to" not in last and last["length_beats"] == pytest.approx(0.45)


def test_808_glide_crosses_into_the_next_chord_when_looped():
    prog = chords.parse_progression("Gm | Eb", 4)
    ev = basslines.bass_events(prog, style="808_glide", octave=1, repeat_to_bars=4)
    cross = [e for e in ev if "glides_to" in e and
             e["start_beat"] + e["length_beats"] > (e["start_beat"] // 4 + 1) * 4]
    assert cross and all(e["start_beat"] % 4 == 3.5 for e in cross)


def test_808_styles_are_dembow_locked():
    prog = chords.parse_progression("Gm", 4)
    ev = basslines.bass_events(prog, style="808_sub", octave=1)
    assert [e["start_beat"] for e in ev] == [0.0, 1.5, 2.0, 3.5]
    assert all(e["pitch"] == 31 for e in ev)          # G1, the sub register


def test_insert_bassline_reports_glides_and_what_the_synth_needs(ctx):
    t = track(ctx, "808")
    r = run(ctx, "insert_bassline", track_id=t, chords="Gm | Eb | Bb | F", style="808_glide",
            octave=1)
    assert r["glides"] >= 4 and "legato" in r["glide_note"] and "BASS_808" in r["glide_note"]
    r = run(ctx, "insert_bassline", track_id=track(ctx, "Sub"), chords="Gm", style="808_sub",
            octave=1)
    assert "glides" not in r


def test_808_and_pluck_setups_use_real_calf_parameter_names():
    for setup in (sounds.BASS_808, sounds.PLUCK_LEAD):
        assert setup["Osc1 Wave"] in range(16)
    assert sounds.BASS_808["Osc1 Wave"] == 3 and sounds.BASS_808["Legato Mode"] == 3  # Sine, Fng Legato
    assert sounds.PLUCK_LEAD["EG1 Sustain"] == 0.0


# ------------------------------------------------------------------ the kit

def test_moombahton_kit_has_tuned_toms_and_an_air_horn(tmp_path):
    files = kits.synth_fx(str(tmp_path))
    names = {os.path.basename(f) for f in files}
    assert {"stem_air_horn.wav", "stem_air_horn_short.wav", "stem_tom_45.wav"} <= names
    k = kits.KITS["Stem Moombahton Kit"]["notes"]
    assert k[58][1] == "stem_air_horn.wav" and k[59][1] == "stem_air_horn_short.wav"
    assert all(k[n][0] == kits.SYNTH for n in (41, 45, 47, 50))
    assert grooves.DRUMS["air_horn"] == 58 and grooves.DRUMS["tom_lo"] == 45


def _read(p):
    with wave.open(p) as w:
        raw = w.readframes(w.getnframes())
        width = w.getsampwidth()
    if width == 2:
        return np.frombuffer(raw, "<i2") / 32768.0
    b = np.frombuffer(raw, np.uint8).reshape(-1, 3)
    x = (b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8)
         | (b[:, 2].astype(np.int32) << 16))
    x = np.where(x >= 1 << 23, x - (1 << 24), x)
    return x / float(1 << 23)


def _peak_hz(x, lo=40, hi=4000):
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    f = np.fft.rfftfreq(len(x), 1 / 48000)
    m = (f >= lo) & (f <= hi)
    return f[m][np.argmax(spec[m])]


def _f0(x, lo=60, hi=1200):
    """Fundamental by harmonic product spectrum (a vowel's loudest
    harmonic is often the 2nd or 3rd)."""
    n = len(x)
    spec = np.abs(np.fft.rfft((x - x.mean()) * np.hanning(n), n * 4))
    f = np.fft.rfftfreq(n * 4, 1 / 48000)
    h = spec.copy()
    for k in (2, 3):
        d = spec[::k]
        h[:len(d)] *= d
    m = (f >= lo) & (f <= hi)
    return f[m][np.argmax(h[m])]


def test_toms_ring_at_their_tuning_and_decay():
    t = np.array(kits._tom(98.0))
    tail = t[int(0.1 * 48000): int(0.4 * 48000)]
    assert abs(_peak_hz(tail) - 98.0) < 4
    assert np.max(np.abs(t[int(0.7 * 48000):])) < 0.2 * np.max(np.abs(t))
    assert abs(t[-1]) < 1e-3                       # faded: no click at the end


def test_air_horn_is_bright_short_and_does_not_clip():
    h = np.array(kits._air_horn(0.85))
    s = np.array(kits._air_horn(0.16))
    assert len(h) == int(0.85 * 48000) and len(s) == int(0.16 * 48000)
    assert np.max(np.abs(h)) <= 0.86
    spec = np.abs(np.fft.rfft(h)) ** 2
    f = np.fft.rfftfreq(len(h), 1 / 48000)
    assert spec[(f > 1000) & (f < 5000)].sum() > spec[f < 300].sum() * 5
    assert abs(h[0]) < 0.05 and abs(h[-1]) < 0.05        # no clicks


# ------------------------------------------------------------------ vocal chops

def test_sung_syllables_follow_their_pitch():
    a = voice.render_vocal_chop([{"syllable": "ah", "start_s": 0, "seconds": 0.3, "pitch": 69},
                                 {"syllable": "oh", "start_s": 0.4, "seconds": 0.3, "pitch": 74}],
                                layers=1, scoop=0)
    assert a.shape[1] == 2
    seg1 = a[int(0.1 * 48000): int(0.25 * 48000), 0]
    seg2 = a[int(0.5 * 48000): int(0.65 * 48000), 0]
    assert abs(_f0(seg1) - 440) < 6
    assert abs(_f0(seg2) - 587.3) < 8


def test_pitch_curve_scoops_and_falls():
    f = voice.pitch_curve(int(0.4 * 48000), 69, scoop=2, bend=-3, vibrato_cents=0)
    assert f[0] == pytest.approx(voice.midi_hz(67), rel=1e-3)
    assert f[int(0.15 * 48000)] == pytest.approx(440, rel=1e-3)
    assert f[-1] == pytest.approx(voice.midi_hz(66), rel=1e-3)


def test_double_is_wide_and_single_is_centred():
    ev = [{"syllable": "ya", "start_s": 0, "seconds": 0.3, "pitch": 67}]
    one = voice.render_vocal_chop(ev, layers=1)
    two = voice.render_vocal_chop(ev, layers=2)
    assert np.allclose(one[:, 0], one[:, 1])
    corr = np.corrcoef(two[:, 0], two[:, 1])[0, 1]
    assert corr < 0.9
    assert np.max(np.abs(two)) == pytest.approx(0.7)


def test_plan_chop_falls_before_rests_and_cycles_syllables():
    plan = voice.plan_chop(["oh", "ay"], [(0, 0.5, 67), (0.5, 0.5, 70), (2, 0.5, 72)])
    assert [p["syllable"] for p in plan] == ["oh", "ay", "oh"]
    assert [p["bend"] for p in plan] == [0.0, -2.0, -2.0]
    assert plan[0]["beats"] == pytest.approx(0.425)


def test_write_wav_stereo(tmp_path):
    p = voice.write_wav_stereo(str(tmp_path / "s.wav"), np.zeros((480, 2)))
    with wave.open(p) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getnframes()) == (2, 3, 480)


def test_render_vocal_chop_follows_the_lead_top_line(ctx):
    t = track(ctx, "Pluck")
    run(ctx, "insert_midi_notes", track_id=t, notes=[
        {"pitch": 67, "start_beat": 8, "length_beats": 0.5},
        {"pitch": 62, "start_beat": 8, "length_beats": 0.5},     # lower note: not sung
        {"pitch": 70, "start_beat": 8.75, "length_beats": 0.5},
        {"pitch": 72, "start_beat": 10, "length_beats": 1.0}])
    r = run(ctx, "render_vocal_chop", text="oh ay ya", follow_track=t, transpose=12)
    assert [s["pitch"] for s in r["syllables"]] == [79, 82, 84]
    assert [s["text"] for s in r["syllables"]] == ["oh", "ay", "ya"]
    assert r["starts_at_beat"] == 8 and r["stereo"] and r["falls"] == 2
    secs = 8 * 60 / 104.0
    assert ctx.bridge.audio[r["track_id"]] == [(r["file"], pytest.approx(secs))]
    with wave.open(r["file"]) as w:
        assert w.getnchannels() == 2


def test_render_vocal_chop_from_notes_a_hey_shout(ctx):
    r = run(ctx, "render_vocal_chop", text="hey", name="Hey",
            notes=[{"beat": 31, "beats": 0.8, "pitch": 64, "bend": -5}], layers=5, breath=0.15)
    assert r["notes_sung"] == 1 and r["falls"] == 1 and r["file"].endswith("Hey.wav")


def test_render_vocal_chop_refusals(ctx):
    bad = registry.execute("render_vocal_chop", {"text": "oh"}, ctx)
    assert "error" in bad
    t = track(ctx, "Empty")
    r = registry.execute("render_vocal_chop", {"text": "oh", "follow_track": t}, ctx)
    assert "has no notes" in r["error"]
    r = run(ctx, "render_vocal_chop", text="oh", notes=[{"beat": 0, "beats": 1, "pitch": 40}])
    assert "transpose by 12" in r["warning"]


# ------------------------------------------------------------------ style guide

@pytest.mark.parametrize("ask", ["diplo", "Major Lazer", "moombahton", "jack u", "dembow"])
def test_style_guide_finds_moombahton(ask):
    assert styles.find_style(ask) == "moombahton"


def test_other_styles_still_resolve():
    assert styles.find_style("deep house") == "deep_house"
    assert styles.find_style("french house") == "french_house"
    assert styles.find_style("tropical house") != "moombahton"


def test_moombahton_guide_picks_the_kit_808_and_chop():
    inst = [{"id": sounds.DRUMKV1, "presets": ["Stem Moombahton Kit"]},
            {"id": sounds.CALF_MONO, "presets": []}]
    g = styles.guide("diplo", inst, [])
    assert g["style"] == "moombahton" and 98 <= g["tempo"] <= 110
    assert g["instruments"]["drums"]["preset"] == "Stem Moombahton Kit"
    assert g["instruments"]["bass"]["instrument_id"] == sounds.CALF_MONO
    assert g["sound_setup"]["bass"]["Legato Mode"] == 3
    assert g["parts"]["vocal_chop"]["tool"] == "render_vocal_chop"
    assert g["parts"]["bass"]["style"] in basslines.BASS_PATTERNS
    for s in g["parts"]["drums"]["styles"].values():
        assert s in grooves.GROOVES
