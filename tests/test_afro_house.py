"""Afro house (2026-11-03): the afro_house grooves, the afro_roll bass, the
Stem Afro House Kit (Hydrogen's circAfrique djembes and duns), the
playbook, the replay, and transport_play from_beat."""
import os
import runpy
from pathlib import Path

import pytest

import stem.bridge.ardour as ardour_mod
import stem.bridge.install as install_mod
from stem import kits, sounds, styles
from stem.bridge.mock import MockBridge
from stem.theory import basslines, chords, grooves
from stem.tools import registry

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
D = grooves.DRUMS


def _bars(notes, lane):
    return sorted({int(n["start_beat"] // 4) for n in notes if n["pitch"] == D[lane]})


def test_congas_call_on_odd_bars_and_bongos_answer_on_even_bars():
    notes = grooves.groove_notes("afro_house", bars=8, seed=1)["notes"]
    congas = set(_bars(notes, "conga_hi"))
    bongos = set(_bars(notes, "bongo_hi"))
    assert {0, 2, 4, 6} <= congas and not congas & {1, 3, 5}
    assert bongos == {1, 3, 5, 7}
    # the toms turn bar 4 and run down in bar 8, nowhere else
    toms = {b for lane in ("tom_hi", "tom_mid", "tom_lo", "tom_floor") for b in _bars(notes, lane)}
    assert toms == {3, 7}


def test_afro_house_swings_the_16ths_but_never_the_kick():
    out = grooves.groove_notes("afro_house", bars=2, seed=0)
    assert out["swing"] == 57
    kicks = [n["start_beat"] for n in out["notes"] if n["pitch"] == D["kick"]]
    assert kicks == [float(b) for b in range(8)]
    shaker = [n["start_beat"] for n in out["notes"] if n["pitch"] == D["shaker"]]
    off = [s for s in shaker if round((s % 0.5), 4) != 0]
    assert off and all(abs((s % 0.5) - (0.25 + 0.035)) < 1e-6 for s in off)


def test_breakdown_groove_has_no_kick_and_no_clap_and_the_peak_adds_bells():
    brk = grooves.groove_notes("afro_house_break", bars=4)["lanes"]
    assert "kick" not in brk and "clap" not in brk and "shaker" in brk
    peak = grooves.groove_notes("afro_house_tribal", bars=4)["lanes"]
    assert {"agogo_hi", "agogo_lo", "kick", "conga_hi"} <= set(peak)
    assert D["agogo_hi"] == 67 and D["agogo_lo"] == 68


def test_afro_roll_bass_rolls_around_the_kick_never_on_it():
    prog = chords.parse_progression("Fm9 | Fm9 | Dbmaj7 | Eb6")
    ev = basslines.bass_events(prog, style="afro_roll", octave=1, repeat_to_bars=8)
    assert len(ev) > 30
    assert all(abs(e["start_beat"] - round(e["start_beat"])) > 1e-6 for e in ev)
    assert all(31 <= e["pitch"] <= 42 + 12 for e in ev)   # sub register, octave lifts


def test_afro_kit_maps_hand_drums_to_the_circafrique_djembes_and_duns(tmp_path):
    k = kits.KITS["Stem Afro House Kit"]["notes"]
    assert k[63] == ("circAfrique v4", "Djembe2 Tone.wav", {})
    assert k[64][1] == "Djembe2 Bass.wav" and k[41][1] == "Dununba1 Head Hit.wav"
    assert k[67][1] == "Sangban1 Bell Hit.wav" and k[68][1] == "Dununba1 Bell.wav"
    assert k[36][1] == "EE_Kick_Hard_1.flac"   # the kick stays electronic and tight
    # with every sample present the kit resolves to real files
    for note, (kit, fn, _p) in k.items():
        if kit == kits.SYNTH:
            continue
        d = tmp_path / kit
        d.mkdir(exist_ok=True)
        (d / (fn or "Ride.wav")).write_bytes(b"RIFF")
    synth = tmp_path / "synth"
    kits.synth_fx(str(synth))
    got = kits.kit_samples("Stem Afro House Kit", [str(tmp_path)], str(synth))
    assert len(got) == len(k)
    # a missing djembe means the kit is not written (no silent notes)
    os.remove(tmp_path / "circAfrique v4" / "Djembe2 Tone.wav")
    with pytest.raises(LookupError):
        kits.kit_samples("Stem Afro House Kit", [str(tmp_path)], str(synth))


def _installed():
    d = {}
    for picks in sounds.ROLE_PICKS.values():
        for iid, preset, _ in picks:
            d.setdefault(iid, []).append(preset)
    return [{"id": k, "presets": [p for p in v if p]} for k, v in d.items()]


def test_keinemusic_finds_the_afro_house_playbook_and_house_still_finds_deep_house():
    for name in ("afro house", "Keinemusic", "afro deep house", "organic house"):
        assert styles.find_style(name) == "afro_house", name
    assert styles.find_style("house") == "deep_house"
    assert styles.find_style("deep house") == "deep_house"
    g = styles.guide("keinemusic", _installed(), [])
    assert g["tempo"] == 121 and g["swing_percent"] == 57 and "missing" not in g
    assert g["instruments"]["drums"]["preset"] == "Stem Afro House Kit"
    assert g["instruments"]["mallet"]["preset"] == "Log Drum"
    styles_used = g["parts"]["drums"]["styles"].values()
    assert all(s in grooves.GROOVES for s in styles_used)
    assert g["parts"]["bass"]["style"] in basslines.BASS_PATTERNS
    assert any("breakdown" in m and "shaker" in m for m in g["movement"])


def _replay(monkeypatch):
    calls = []

    def execute(tool, kw, ctx):
        calls.append((tool, kw))
        if tool == "get_style_guide":
            return styles.guide(kw["style"], _installed(), [])
        return {"ok": True, "track_id": "T1"}
    monkeypatch.setattr(registry, "execute", execute)
    monkeypatch.setattr(ardour_mod, "ArdourBridge", lambda **kw: object())
    monkeypatch.setattr(install_mod, "install_bridge_impl", lambda *a, **k: {})
    g = runpy.run_path(str(EXAMPLES / "afro_house_track.py"))
    return g, calls


def test_replay_arguments_validate_against_every_tool_schema(monkeypatch):
    g, calls = _replay(monkeypatch)
    assert g["ERRORS"] == []
    for tool, kw in calls:
        registry.get(tool).schema(**kw)       # raises on a bad argument


def test_replay_breakdown_is_only_chant_pad_and_shaker(monkeypatch):
    g, calls = _replay(monkeypatch)
    BREAK, BUILD = g["BREAK"], g["BUILD"]

    def covers(kw):
        a = kw.get("start_beat", 0)
        return a < BUILD and a + kw.get("bars", 0) * 4 > BREAK
    drums = [kw for t, kw in calls if t == "insert_drum_pattern" and covers(kw)]
    assert drums == [dict(drums[0])] and drums[0]["track_id"] == "Tops"
    assert drums[0]["parts"] == ["shaker"]
    notes = [kw for t, kw in calls if t in ("insert_bassline", "insert_midi_notes") and
             any(BREAK <= n["start_beat"] < BUILD for n in kw.get("notes", []))]
    assert notes == []
    bass_starts = [kw["start_beat"] for t, kw in calls if t == "insert_bassline"]
    assert bass_starts == [g["GROOVE"], g["PEAK"]]
    voices = {kw["name"]: kw for t, kw in calls if t == "render_vocal_chop"}
    assert voices["Chant Break"]["voice"] == "male" and voices["Chant Break"]["layers"] >= 3
    assert all(BREAK <= n["beat"] < BUILD for n in voices["Chant Break"]["notes"])


def test_replay_pumps_the_sub_from_the_kick_and_folds_it_to_mono(monkeypatch):
    g, calls = _replay(monkeypatch)
    pumps = [kw for t, kw in calls if t == "add_sidechain_pump" and kw["track_id"] == "Bass"]
    assert pumps and all(kw["kick_track_id"] == "Kick" for kw in pumps)
    assert ("set_plugin_parameter", {"track_id": "Bass", "plugin": "Stereo Balance Control",
                                     "parameter": "Channel Assignment", "value": 4}) in calls
    # no set_track_gain on a fader that follows automation (Pad, Riser: Stem refuses it)
    gains = {kw["track_id"] for t, kw in calls if t == "set_track_gain"}
    automated = {kw["track_id"] for t, kw in calls if t == "write_automation" and kw["parameter"] == "gain"}
    assert not gains & automated and "Riser" not in gains


def test_transport_play_from_beat_locates_then_rolls():
    from stem.agent.loop import ToolContext
    b = MockBridge()
    ctx = ToolContext(bridge=b)
    registry.execute("set_tempo", {"bpm": 121}, ctx)
    r = registry.execute("transport_play", {"from_beat": 288}, ctx)
    assert r["playing"] and r["from_beat"] == 288
    assert b.playing and abs(b.playhead - 288 * 60 / 121) < 1e-6
    assert abs(r["from_seconds"] - 142.81) < 0.01
    registry.execute("transport_stop", {}, ctx)
    assert registry.execute("transport_play", {}, ctx) == {"playing": True}
    assert b.playhead == 0.0                     # no from_beat: from the start, as before
    assert "error" in registry.execute("transport_play", {"from_beat": -1}, ctx)


def test_ardour_bridge_asks_the_lua_bridge_not_to_relocate():
    sent = []
    b = ardour_mod.ArdourBridge.__new__(ardour_mod.ArdourBridge)
    b._call = lambda m, a=None: sent.append((m, a))
    b.transport_play(from_start=False)
    b.transport_play()
    assert sent == [("transport_play", {"from_start": False}), ("transport_play", {})]
