"""Stem's ears (2026-11-04): the DSP, the critic, add_eq, listen and the
closed auto_mix loop, all against the MockBridge's little synth
(stem/ears/mock_render.py). The live numbers are in LIVE_ARDOUR.md."""
import math
import re

import numpy as np
import pytest

from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.ears import analysis as A
from stem.ears import critic as C
from stem.tools import registry
from stem.tools import ears as E

SR = 48000


@pytest.fixture(autouse=True)
def _render_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("STEM_RENDER_DIR", str(tmp_path / "ears"))


def tone(f, sec=4.0, amp=0.5, sr=SR):
    t = np.arange(int(sec * sr)) / sr
    return amp * np.sin(2 * np.pi * f * t)


# ------------------------------------------------------------ analysis

def test_lufs_matches_bs1770_reference_tones():
    # a 997 Hz sine at -6 dBFS on both channels reads -6.02 LUFS; on one
    # channel at 0 dBFS -3.01 LUFS (BS.1770-4 calibration)
    x = np.stack([tone(997, 10)] * 2, 1)
    assert A.integrated_lufs(x, SR) == pytest.approx(-6.02, abs=0.05)
    y = np.stack([tone(997, 10, 1.0), np.zeros(10 * SR)], 1)
    assert A.integrated_lufs(y, SR) == pytest.approx(-3.01, abs=0.05)


def test_lufs_gating_ignores_silence():
    x = np.stack([tone(997, 5)] * 2, 1)
    padded = np.vstack([x, np.zeros((10 * SR, 2))])
    # (the few 400 ms blocks straddling the edge pass the gates a little lower)
    assert A.integrated_lufs(padded, SR) == pytest.approx(A.integrated_lufs(x, SR), abs=0.2)
    assert A.integrated_lufs(np.zeros((SR * 2, 2)), SR) == float("-inf")


def test_true_peak_sees_intersample_peaks():
    # fs/4 sine sampled at 45 degrees: every sample is at 0.707, the wave peaks at 1.0
    n = np.arange(SR)
    x = np.sin(2 * np.pi * n / 4 + np.pi / 4)[:, None]
    assert A.sample_peak_db(x) == pytest.approx(-3.01, abs=0.05)
    assert A.true_peak_db(x, SR) > -0.5


def test_short_term_curve_and_loudness_range():
    quiet = np.stack([tone(997, 10, 0.05)] * 2, 1)
    loud = np.stack([tone(997, 10, 0.5)] * 2, 1)
    x = np.vstack([quiet, loud])
    t, st = A.short_term(x, SR, hop=1.0)
    assert len(t) == len(st) and st[0] < st[-1] - 15
    assert 15 < A.loudness_range(x, SR) < 21


def test_band_levels_put_a_tone_in_its_band():
    b = A.band_levels(np.stack([tone(3000)] * 2, 1), SR)
    assert b["presence"] > -0.5 and b["sub"] < -40


def test_low_mono_tells_mono_from_wide():
    m = np.stack([tone(60)] * 2, 1)
    w = np.stack([tone(60), tone(60.7)], 1)
    assert A.low_mono(m, SR)["side_to_mid_db"] < -60
    assert A.low_mono(w, SR)["side_to_mid_db"] > -10


def test_masking_finds_the_band_and_the_span():
    sec = 8
    t = np.arange(sec * SR) / SR
    vocal = sum(np.sin(2 * np.pi * 220 * k * t) / k for k in range(1, 6)) * 0.2
    vocal[: 2 * SR] = 0                       # the vocal enters at 2 s
    pad = 0.6 * np.sin(2 * np.pi * 440 * t) + 0.6 * np.sin(2 * np.pi * 660 * t)
    m = A.masking(np.stack([vocal] * 2, 1), np.stack([pad] * 2, 1), SR, t0=60.0)
    assert m["masked"] and m["margin_db"] > 6
    assert 350 < m["centre_hz"] < 800
    assert m["span_s"][0] >= 61.5 and m["span_s"][1] <= 68.5
    quiet = A.masking(np.stack([vocal] * 2, 1), np.stack([pad * 0.01] * 2, 1), SR)
    assert not quiet["masked"]


def _kick_and_bass(duck_db):
    sec, bpm = 8, 120
    beat = 60 / bpm
    t = np.arange(sec * SR) / SR
    kick = np.zeros_like(t)
    hits = [i * beat for i in range(int(sec / beat))]
    for h in hits:
        i = int(h * SR)
        n = int(0.2 * SR)
        tt = np.arange(n) / SR
        kick[i:i + n] += np.sin(2 * np.pi * 60 * tt) * np.exp(-tt * 15)
    env = np.ones_like(t)
    for h in hits:
        tt = t - h
        sel = (tt >= 0) & (tt < 0.3)
        env[sel] = np.minimum(env[sel], 10 ** (-duck_db / 20) + (1 - 10 ** (-duck_db / 20)) * (tt[sel] / 0.3))
    bass = 0.5 * np.sin(2 * np.pi * 55 * t) * env
    return kick, bass, hits, beat


def test_kick_bass_reads_the_sidechain_dip():
    k, b, hits, beat = _kick_and_bass(0)
    flat = A.kick_bass(k, b, SR, hits, beat)
    k, b, hits, beat = _kick_and_bass(9)
    ducked = A.kick_bass(k, b, SR, hits, beat)
    assert abs(flat["dip_db"]) < 1
    assert ducked["dip_db"] > 3
    assert ducked["clash_db"] < flat["clash_db"]


def test_onsets_find_kicks():
    k, _, hits, _ = _kick_and_bass(0)
    found = A.onsets(k, SR)
    assert len(found) == len(hits)
    assert max(abs(a - b) for a, b in zip(found, hits)) < 0.03


# ------------------------------------------------------------ critic

def test_roles_from_names():
    assert [C.role_of(n) for n in ("Kick", "Bass", "Chant Peak", "Log Drum", "Pad", "Tops", "Perc", "Riser")] == \
        ["kick", "bass", "vocal", "lead", "pad", "tops", "perc", "fx"]


def _report(**over):
    rep = {"mix": {"integrated_lufs": -13.0, "true_peak_dbtp": -2.0, "low_end": {"side_to_mid_db": -30},
                   "harsh_2_5k_db": -20, "crest_db": 12},
           "roles": {"Kick": "kick", "Pad": "pad", "Chant": "vocal"},
           "tracks": {"Kick": {"integrated_lufs": -15, "audible": True},
                      "Pad": {"integrated_lufs": -24, "audible": True},
                      "Chant": {"integrated_lufs": -20, "audible": True}},
           "masking": []}
    rep.update(over)
    return rep


def test_clean_report_has_no_fixes():
    f = C.critique(_report(), "afro house")
    assert not [x for x in f if x.get("fix")]


def test_masking_message_names_band_dB_time_and_move():
    rep = _report(masking=[{"masked": True, "masker": "Pad", "target": "Chant", "band_hz": [1200, 3000],
                            "centre_hz": 1900, "octaves": 1.3, "margin_db": 6.0, "span_s": [63, 95]}])
    f = C.critique(rep, "afro house")[0]
    assert f["kind"] == "masking"
    assert re.match(r"Pad masks Chant 1\.2 kHz–3\.0 kHz by \+6\.0 dB at 1:03–1:35 → -4\.5 dB bell at 1\.9 kHz on Pad",
                    f["message"]), f["message"]
    assert f["fix"] == {"action": "bell", "track": "Pad", "freq_hz": 1900, "gain_db": -4.5, "bandwidth_oct": 1.3}


def test_balance_never_pushes_a_masker_back_up():
    quiet_pad = _report(tracks={"Kick": {"integrated_lufs": -15, "audible": True},
                                "Pad": {"integrated_lufs": -30, "audible": True}})
    assert any(x["kind"] == "balance" and x["fix"]["delta_db"] > 0 for x in C.critique(quiet_pad, "afro house"))
    quiet_pad["masking"] = [{"masked": False, "masker": "Pad", "target": "Chant", "worst_margin_db": -1.0}]
    assert not any(x["kind"] == "balance" for x in C.critique(quiet_pad, "afro house"))


def test_two_bells_on_one_track_in_one_round_merge():
    m = lambda c, mg: {"masked": True, "masker": "Pad", "target": "Chant", "band_hz": [c * 0.8, c * 1.25],
                       "centre_hz": c, "octaves": 0.66, "margin_db": mg, "span_s": None}
    f = C.critique(_report(masking=[m(250, 8.0), m(300, 5.0)]), None)
    bells = [x for x in f if (x.get("fix") or {}).get("action") == "bell"]
    assert len(bells) == 1 and bells[0]["fix"]["freq_hz"] == 250


def test_silence_is_said_not_scored():
    rep = _report(mix={"integrated_lufs": float("-inf")})
    f = C.critique(rep)
    assert f[0]["kind"] == "silence" and C.score(f) == 0


def test_true_peak_and_sidechain_findings():
    rep = _report(mix={"integrated_lufs": -6.5, "true_peak_dbtp": 0.4, "low_end": {"side_to_mid_db": -30},
                       "harsh_2_5k_db": -20, "crest_db": 6},
                  kick_bass={"kick": "Kick", "bass": "Bass", "dip_db": 0.2, "clash_db": -2.0, "kick_hz": 58})
    kinds = {x["kind"]: x for x in C.critique(rep)}
    assert kinds["true_peak"]["fix"]["delta_db"] == pytest.approx(-1.7)
    assert kinds["sidechain"]["fix"] == {"action": "pump", "track": "Bass", "kick": "Kick"}
    assert kinds["clash"]["fix"]["only_if_pumped"] is True
    assert "dynamics" in kinds


# ------------------------------------------------------------ tools on the mock

def session(pad_db=0.0, bass="held"):
    b = MockBridge()
    b.tempo = 120
    ctx = ToolContext(bridge=b)
    X = lambda t, **k: registry.execute(t, k, ctx)
    ids = {n: X("create_midi_track", name=n)["track_id"] for n in ("Kick", "Bass", "Pad", "Chant")}
    X("insert_midi_notes", track_id=ids["Kick"], notes=[
        {"pitch": 36, "start_beat": i, "length_beats": 0.25, "velocity": 110} for i in range(16)])
    if bass == "held":
        bn = [{"pitch": 29, "start_beat": i * 4, "length_beats": 3.9, "velocity": 100} for i in range(4)]
    else:
        bn = [{"pitch": 29, "start_beat": i + 0.5, "length_beats": 0.4, "velocity": 100} for i in range(16)]
    X("insert_midi_notes", track_id=ids["Bass"], notes=bn)
    X("insert_midi_notes", track_id=ids["Pad"], notes=[
        {"pitch": p, "start_beat": i * 4, "length_beats": 4, "velocity": 90} for i in range(4) for p in (53, 56, 60)])
    X("insert_midi_notes", track_id=ids["Chant"], notes=[
        {"pitch": p, "start_beat": i * 2, "length_beats": 1.5, "velocity": 100}
        for i, p in enumerate([53, 56, 58, 60, 58, 56, 53, 51])])
    for n, g in (("Kick", 0), ("Bass", -8 if bass != "held" else 0), ("Pad", pad_db), ("Chant", -6)):
        X("set_track_gain", track_id=ids[n], gain_db=g)
    return b, ctx, ids


def test_add_eq_adds_ace_eq_and_reuses_sections():
    b, ctx, ids = session()
    r = registry.execute("add_eq", {"track_id": ids["Pad"], "bands": [
        {"freq_hz": 400, "gain_db": -4, "bandwidth_oct": 1.0}]}, ctx)
    assert r["plugin"] == "ACE EQ" and r["bands"][0]["section"] == "1" and r["action_id"]
    p = b.get_plugins(ids["Pad"], "ACE EQ", True)["plugins"][0]
    vals = {q["name"]: q["value"] for q in p["parameters"]}
    assert vals["Frequency 1"] == 400 and vals["Gain 1"] == -4 and vals["Filter 1"] == 1
    # a bell a sixth of an octave away replaces that band; one far away takes section 2
    r2 = registry.execute("add_eq", {"track_id": ids["Pad"], "bands": [
        {"freq_hz": 440, "gain_db": -6}, {"freq_hz": 3000, "gain_db": -2, "bandwidth_oct": 1.5},
        {"kind": "high_shelf", "freq_hz": 9000, "gain_db": 2}]}, ctx)
    assert [x["section"] for x in r2["bands"]] == ["1", "2", "H"]
    assert len([q for q in b.get_plugins(ids["Pad"])["plugins"] if q["name"] == "ACE EQ"]) == 1
    # one undo takes the whole call back
    registry.execute("undo", {"action_id": r2["action_id"]}, ctx)
    vals = {q["name"]: q["value"] for q in b.get_plugins(ids["Pad"], "ACE EQ", True)["plugins"][0]["parameters"]}
    assert vals["Frequency 1"] == 400 and vals["Filter 2"] == 0


def test_eq_section_choice():
    band = E.EqBand(freq_hz=1000, gain_db=-3)
    assert E.eq_section_for({}, band) == "1"
    full = {f"Filter {s}": 1 for s in "1234"} | {f"Gain {s}": -1.0 * int(s) for s in "1234"} | \
        {f"Frequency {s}": 100.0 * 4 ** int(s) for s in "1234"}
    assert E.eq_section_for(full, E.EqBand(freq_hz=2500, gain_db=-3)) == "1"   # gentlest band gives way
    assert E.eq_section_for(full, E.EqBand(freq_hz=1700, gain_db=-3)) == "2"   # near 1600 Hz
    assert E.eq_section_for({}, E.EqBand(kind="low_shelf", freq_hz=80, gain_db=-3)) == "L"


def test_listen_renders_mix_and_parts_and_changes_nothing():
    b, ctx, ids = session(pad_db=6)
    depth = len(b._undo_stack)
    r = registry.execute("listen", {"start_beat": 0, "end_beat": 16}, ctx)
    assert "error" not in r, r
    assert len(b._undo_stack) == depth                     # undo-neutral
    assert [x["solo"] for x in b.renders] == [None] + [[ids[n]] for n in ("Kick", "Bass", "Chant", "Pad")]
    assert r["roles"] == {ids["Kick"]: "kick", ids["Bass"]: "bass", ids["Chant"]: "vocal", ids["Pad"]: "pad"}
    assert any(c.startswith("Pad sits") for c in r["critique"])
    assert any("sidechain pump on Bass from Kick" in c for c in r["critique"])
    assert r["mix"]["short_term_lufs"] and r["kick_bass"]["hits_from"] == "midi"


def test_listen_solo_set_and_bad_range():
    b, ctx, ids = session()
    r = registry.execute("listen", {"start_beat": 0, "end_beat": 8, "solo": [ids["Pad"], ids["Chant"]],
                                    "tracks": []}, ctx)
    assert b.renders[0]["solo"] == [ids["Pad"], ids["Chant"]] and "tracks" in r
    assert "error" in registry.execute("listen", {"start_beat": 8, "end_beat": 4}, ctx)


def _state(b):
    return ({t: (v.gain_db, [p.get("name") for p in v.plugins]) for t, v in b.tracks.items()},
            {t: {k: list(l["points"]) for k, l in lanes.items()} for t, lanes in b.automation.items()})


def test_auto_mix_fixes_a_muddy_mix_and_one_undo_takes_it_all_back():
    b, ctx, ids = session(pad_db=6)
    before = _state(b)
    r = registry.execute("auto_mix", {"start_beat": 0, "end_beat": 16, "max_rounds": 4}, ctx)
    assert "error" not in r, r
    assert r["score_after"] < r["score_before"] / 3
    assert r["after"]["bass_dip_db"] >= 3 > r["before"]["bass_dip_db"]
    assert r["after"]["Pad_vs_kick_lu"] < r["before"]["Pad_vs_kick_lu"] - 8
    assert r["after"]["low_side_db"] < -20 < r["before"]["low_side_db"]
    tools = {t for rd in r["rounds"] for f in rd["fixes"] for t in f["tools"]}
    assert {"set_track_gain", "add_sidechain_pump", "set_plugin_parameter"} <= tools
    assert r["rounds"][0]["critique"] and r["rounds"][0]["fixes"][0]["did"]
    assert _state(b) != before
    u = registry.execute("undo", {"action_id": r["action_id"]}, ctx)
    assert u.get("undone") or u.get("ok", True)
    assert _state(b) == before


def test_auto_mix_on_a_clean_mix_does_nothing():
    b, ctx, ids = session(pad_db=-20, bass="offbeat")
    for n, g in (("Kick", -6), ("Bass", -6), ("Chant", -17)):
        registry.execute("set_track_gain", {"track_id": ids[n], "gain_db": g}, ctx)
    registry.execute("add_effect", {"track_id": ids["Bass"], "effect_id": "http://gareus.org/oss/lv2/balance"}, ctx)
    registry.execute("set_plugin_parameter", {"track_id": ids["Bass"], "plugin": "Stereo Balance Control",
                                              "parameter": "Channel Assignment", "value": 4}, ctx)
    registry.execute("add_effect", {"track_id": ids["Pad"], "effect_id": "http://gareus.org/oss/lv2/balance"}, ctx)
    registry.execute("set_plugin_parameter", {"track_id": ids["Pad"], "plugin": "Stereo Balance Control",
                                              "parameter": "Channel Assignment", "value": 4}, ctx)
    r = registry.execute("auto_mix", {"start_beat": 0, "end_beat": 16}, ctx)
    fixable = [f for rd in r["rounds"] for f in rd["fixes"]]
    assert r["stopped"] == "targets met" and not fixable and r.get("noop"), r["rounds"][0]["critique"]


def test_auto_mix_takes_back_a_round_that_measured_worse(monkeypatch):
    b, ctx, ids = session(pad_db=6)
    scores = iter([10.0, 20.0, 1.0, 1.0])
    real = C.critique

    def fake(report, style=None):
        f = real(report, style)
        s = next(scores)
        return [dict(x, severity=0) for x in f] + [{"kind": "x", "severity": s, "message": "m", "fix": None}]
    monkeypatch.setattr(E.C, "critique", fake)
    before = _state(b)
    r = E.do_auto_mix(ctx, E.AutoMixArgs(start_beat=0, end_beat=16, max_rounds=3))
    assert "taken back" in r["stopped"] and r["rounds"][1]["reverted_previous"]
    assert _state(b) == before and r.get("noop")
    assert r["score_after"] == 10.0


def test_render_audio_contract_on_the_live_bridge(monkeypatch):
    from stem.bridge.ardour import ArdourBridge
    br = ArdourBridge.__new__(ArdourBridge)
    br.rpc_timeout = 5.0
    seen = {}

    def fake(method, args=None):
        seen.update(method=method, args=args, timeout=br.rpc_timeout)
        return {"ok": True, "file": "/x/m.wav", "sample_rate": 48000}
    br._call = fake
    assert br.render_audio(8, 16, "/x", "m", solo=["Pad"])["file"] == "/x/m.wav"
    assert seen["method"] == "render_audio" and seen["args"]["solo"] == ["Pad"] and seen["timeout"] >= 600
    assert br.rpc_timeout == 5.0
    br._call = lambda m, a=None: {"ok": False, "error": "Ardour's export wrote no file"}
    with pytest.raises(RuntimeError, match="wrote no file"):
        br.render_audio(0, 4, "/x")


def test_lua_render_is_undo_neutral_and_restores_mutes():
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "stem/bridge/bridge_impl.lua").read_text()
    body = src[src.index("function handlers.render_audio"):]
    body = body[:body.index("\nend\n")]
    assert "journal" not in body and "begin_reversible_command" not in body
    assert "simple_export" in body and "set_range (s, e)" in body
    # the mutes are put back after the pcall, before any error is raised
    restore = body.index("sv[1]:mute_control ():set_value (sv[2]")
    assert body.index("pcall") < restore < body.index('fail ("render_audio: export failed')
