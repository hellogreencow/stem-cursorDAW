"""The hit's new sound (2026-11-04): Surge XT presets by role, Stem's
synthesized Punch House Kit, vocal chops of the memo, the reference target
and auto_mix's tonal match, the drop loudness calibration. No Ardour."""
import json
import os
import re

import numpy as np
import pytest

from stem import drumsynth as DS
from stem import ideas
from stem import kits
from stem import surge as SG
from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.ears import chops as CH
from stem.ears import reference as R
from stem.tools import registry
import stem.tools.hum as TH

import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_hit import G, _fake, _notes  # noqa: E402


# ------------------------------------------------------------------ Surge XT

def _juce_ref(data: bytes) -> str:
    """JUCE MemoryBlock::toBase64Encoding, written the slow obvious way."""
    v = int.from_bytes(data, "little")
    out = []
    for _ in range((len(data) * 8 + 5) // 6):
        out.append(SG.JUCE_B64[v & 63])
        v >>= 6
    return f"{len(data)}." + "".join(out)


@pytest.mark.parametrize("data", [b"", b"\x00", b"sub3", bytes(range(256)) * 3])
def test_juce_base64_matches_juce_and_round_trips(data):
    enc = SG.juce_base64(data)
    assert enc == _juce_ref(data)
    assert SG.juce_base64_decode(enc) == data


def test_patch_state_strips_the_fxp_header():
    fxp = b"CcnK" + b"\x00" * 52 + b"\x00\x00\x00\x09" + b"sub3<xml/>"
    assert len(fxp) - len(b"sub3<xml/>") == SG.FXP_HEADER
    assert SG.patch_state(fxp) == b"sub3<xml/>"
    assert SG.patch_state(b"sub3abc") == b"sub3abc"
    with pytest.raises(ValueError):
        SG.patch_state(b"RIFF....")


def _factory(tmp_path):
    root = tmp_path / "patches_factory"
    for role, picks in SG.ROLE_PATCHES.items():
        for patch, _ in picks:
            p = root / (patch + ".fxp")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"CcnK" + b"\x00" * 56 + b"sub3" + patch.encode())
    return root


def test_surge_install_writes_presets_with_the_patch_as_state(tmp_path):
    r = SG.install(dest=str(tmp_path / "lv2"), factory=str(_factory(tmp_path)))
    assert r["bundle"] and not r["skipped"]
    assert "Stem pluck_lead: Nice Pluck 3" in r["presets"]
    man = (tmp_path / "lv2" / SG.BUNDLE / "manifest.ttl").read_text()
    assert man.count("pset:Preset") == len(r["presets"])
    ttl = (tmp_path / "lv2" / SG.BUNDLE / "stem_pluck_lead_nice_pluck_3.ttl").read_text()
    assert f"<{SG.STATE_KEY}>" in ttl and 'rdfs:label "Stem pluck_lead: Nice Pluck 3"' in ttl
    state = re.search(r'StateString> "([^"]+)"', ttl).group(1)
    assert SG.juce_base64_decode(state) == b"sub3Plucks/Nice Pluck 3"


def test_surge_install_without_factory_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(SG, "FACTORY_DIRS", ())
    r = SG.install(dest=str(tmp_path / "lv2"))
    assert r["bundle"] is None and r["skipped"]


def test_surge_pick_by_role():
    assert SG.pick("pluck_lead") == (SG.SURGE_URI, "Stem pluck_lead: Nice Pluck 3")
    assert SG.pick("bass", {"Stem bass: Deep End"}) == (SG.SURGE_URI, "Stem bass: Deep End")
    assert SG.pick("bass", set()) is None and SG.pick("nope") is None


def test_bridge_counts_surge_as_an_instrument():
    src = open(os.path.join(os.path.dirname(__file__), "..", "stem", "bridge", "bridge_impl.lua")).read()
    known = src[src.index("local KNOWN_INSTRUMENT_URIS"):src.index("local function info_is_instrument")]
    assert SG.SURGE_URI in known


# ------------------------------------------------------------------ drums

def test_punch_kick_has_a_transient_and_a_tuned_body():
    k = DS.kick()
    m = DS.measure(k)
    assert m["attack_ms"] < 2 and m["click_db"] > -30 and m["low_share_db"] > -3
    X = np.abs(np.fft.rfft(k[int(0.06 * DS.SR):])) ** 2
    f = np.fft.rfftfreq(k.size - int(0.06 * DS.SR), 1 / DS.SR)
    assert 45 < f[np.argmax(X)] < 60                      # the body sits at Ab1 (51.9 Hz)


def test_clap_is_three_bursts_then_a_tail():
    c = DS.clap()
    env = np.abs(c)
    win = int(0.002 * DS.SR)
    e = np.convolve(env, np.ones(win) / win, "same")
    peaks = [int(t * DS.SR) for t in (0.0, 0.010, 0.021, 0.031)]
    for p in peaks:
        assert e[p:p + win * 2].max() > 0.2 * e.max()
    assert DS.measure(c)["low_share_db"] < -25


def test_hats_are_all_top():
    assert DS.measure(DS.hat())["low_share_db"] < -60
    assert DS.hat(True).size > DS.hat().size


def test_punch_kit_in_kits_and_written_by_synth_fx(tmp_path):
    kit = kits.KITS["Stem Punch House Kit"]["notes"]
    assert kit[36][0] == kits.SYNTH and kit[36][1] == "stem_punch_kick.wav"
    files = {os.path.basename(p) for p in kits.synth_fx(str(tmp_path))}
    assert {"stem_punch_kick.wav", "stem_punch_clap.wav", "stem_punch_hat.wav", "stem_punch_hat_open.wav"} <= files


# ------------------------------------------------------------------ reference

def _noise(slope_db_oct=0.0, sec=8.0, sr=48000, seed=0):
    rng = np.random.default_rng(seed)
    n = int(sec * sr)
    X = np.fft.rfft(rng.standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / sr)
    X *= np.maximum(f, 20) ** (slope_db_oct / (20 * np.log10(2)))
    y = np.fft.irfft(X, n)
    y = 0.2 * y / np.std(y)
    return np.stack([y, y], axis=1), sr


def test_shipped_target_is_documented():
    t = R.load_target("house_drop")
    assert t["n"] == 10 and len(t["mean_db"]) == len(R.CENTRES) == len(t["std_db"])
    assert all("creativecommons.org" in s["license"] and s["url"].startswith("https://archive.org/") for s in t["sources"])
    assert -13 < t["lufs"] < -7
    # a house drop's spectrum falls with frequency
    assert t["mean_db"][R.CENTRES.index(80)] > t["mean_db"][R.CENTRES.index(1000)] > t["mean_db"][R.CENTRES.index(10000)]


def test_profile_distance_and_eq_point_the_right_way():
    dark, sr = _noise(-4.5)
    bright, _ = _noise(0.0)
    tgt = R.build_target([R.profile(dark, sr)])
    assert R.distance(R.profile(dark, sr), tgt)["tonal_db"] < 0.5
    pb = R.profile(bright, sr)
    d = R.distance(pb, tgt)
    assert d["tonal_db"] > 5 and d["bands"]["8000"] > 0 > d["bands"]["63"]
    moves = {m["kind"]: m["gain_db"] for m in R.tonal_eq(pb, tgt)}
    assert moves["highshelf"] < 0 and moves["lowshelf"] > 0
    assert all(abs(g) <= 6 for g in moves.values())
    # a second pass adds to what the EQ already does
    again = {m["kind"]: m["gain_db"] for m in R.tonal_eq(pb, tgt, current={10000.0: -4.0})}
    assert again["highshelf"] == pytest.approx(max(-9.0, moves["highshelf"] - 4.0), abs=0.11)


def test_loudest_window_finds_the_loud_part():
    x, sr = _noise(0.0, sec=60)
    x[: 40 * sr] *= 0.1
    a, b = R.loudest_window(x, sr, 15)
    assert a >= 38 and b - a == pytest.approx(15, abs=0.1)


# ------------------------------------------------------------------ chops

def test_resonator_rings_at_the_note():
    rng = np.random.default_rng(1)
    burst = rng.standard_normal(2000) * np.exp(-np.arange(2000) / 300)
    y = CH.chop(burst, 69, 0.5)
    X = np.abs(np.fft.rfft(y[2400:])) ** 2
    f = np.fft.rfftfreq(y.size - 2400, 1 / CH.SR)
    assert abs(f[np.argmax(X)] - 440) < 8 or abs(f[np.argmax(X)] - 880) < 12
    # the loop filter darkens it: little left above 8 kHz once it rings
    assert X[f > 8000].sum() < 0.05 * X.sum()


@pytest.mark.parametrize("seconds", [0.2231, 0.37190082644628097, 1.0])
def test_chop_is_exactly_the_note_long(seconds):
    seg = np.random.default_rng(3).standard_normal(int(0.2 * CH.SR))
    assert CH.chop(seg, 72, seconds).size == max(int(seconds * CH.SR), 64)


def test_render_places_chops_on_the_beats_and_picks_syllables():
    sr = CH.SR
    memo = np.random.default_rng(2).standard_normal(sr) * 0.3
    hits = [{"start": 0.1, "end": 0.3, "part": "pon"}, {"start": 0.4, "end": 0.5, "part": "cha"}]
    notes = [{"beat": 4, "pitch": 72, "beats": 1.0}, {"beat": 6, "pitch": 75, "beats": 0.25}]
    out, info = CH.render(memo, hits, notes, 120)
    assert info["syllables"] == {"pon": 1, "cha": 1} and out.shape[1] == 2
    e = np.abs(out[:, 0])
    assert e[: int(1.99 * sr)].max() == 0 and e[int(2.0 * sr):int(2.1 * sr)].max() > 0
    assert e[int(3.0 * sr):int(3.1 * sr)].max() > 0


# ------------------------------------------------------------------ the hit with Surge

SURGE_PRESETS = [SG.preset_label(r, p) for r, picks in SG.ROLE_PATCHES.items() for p, _ in picks]


def _surge_fake(calls):
    base = _fake(calls)

    def ex(tool, **kw):
        if tool == "list_instruments":
            calls.append((tool, kw))
            return {"instruments": [{"id": SG.SURGE_URI, "presets": SURGE_PRESETS},
                                    {"id": kits.DRUMKV1_URI, "presets": ["Stem Punch House Kit"]}]}
        return base(tool, **kw)
    return ex


def test_build_hit_with_surge_and_chops():
    calls = []
    r = ideas.build_hit(_surge_fake(calls), None, 5, "minor", groove=G, bpm=121, sound="surge",
                        vocal="chops", memo_path="m.m4a")
    assert not r["errors"] and r["sound"] == "surge" and r["vocal"] == "chops"
    made = {kw["name"]: kw for t, kw in calls if t == "create_midi_track"}
    assert made["Lead"]["instrument_id"] == SG.SURGE_URI and made["Lead"]["preset"] == "Stem pluck_lead: Nice Pluck 1"
    assert made["Bass"]["preset"].startswith("Stem bass:") and made["Drums"]["preset"] == "Stem Punch House Kit"
    assert made["Hats"]["preset"] == "Stem Punch House Kit"
    # no robot voice, his chops instead, on the sung notes of both drops and the break
    assert not [1 for t, _ in calls if t == "render_vocal_chop"]
    ch = [kw for t, kw in calls if t == "render_memo_chops"][0]
    beats = [n["beat"] for n in ch["notes"]]
    assert ch["memo_path"] == "m.m4a" and min(beats) >= 80 and max(beats) < 272
    # stabs voiced under the lead; no Calf chorus on a Surge lead
    stabs = [kw for t, kw in calls if t == "insert_chords" and kw["track_id"] == "Stabs"]
    lead_low = min(n["pitch"] for n in _notes(calls, "Lead"))
    assert all(s["high"] < lead_low for s in stabs)
    assert not [kw for t, kw in calls if t == "add_effect" and kw.get("effect_id") == "Calf Multi Chorus"]
    gains = {kw["track_id"]: kw["gain_db"] for t, kw in calls if t == "set_track_gain"}
    assert gains["Lead"] > gains["Stabs"] and "Vocal" not in gains
    eqs = {kw["track_id"] for t, kw in calls if t == "add_eq"}
    assert {"Beatbox", "Hats", "Lead", "Vocal Chops"} <= eqs
    drive = [kw for t, kw in calls if t == "write_automation" and kw.get("plugin_parameter") == "Input Gain"][0]
    assert drive["points"] == ideas.hit_drive_points(ideas.HIT_DRIVE_SURGE)
    for t, kw in calls:
        if t != "list_instruments":
            registry.get(t).schema(**kw)


def test_build_hit_surge_falls_back_or_refuses_without_presets():
    calls = []
    r = ideas.build_hit(_fake(calls), None, 5, "minor", groove=G, sound="auto")
    assert r["sound"] == "stock" and not r["errors"]
    r = ideas.build_hit(_fake([]), None, 5, "minor", groove=G, sound="surge")
    assert "Surge XT" in r["error"]


def test_drive_calibration_math():
    D = dict(ideas.HIT_DRIVE_SURGE)
    up = ideas.drive_for_lufs(D, -11.5, -9.5)
    assert up["drop"] == pytest.approx(D["drop"] + 2 / 0.7, abs=0.01) and up["pre"] == D["pre"]
    assert ideas.drive_for_lufs(D, 0, -9.5)["drop"] == 0.0
    assert ideas.drive_for_lufs(D, -40, -9.5)["drop"] == 16.0
    pts = ideas.hit_drive_points(up)
    assert {p["beat"]: p["value"] for p in pts}[ideas.H_DROP] == up["drop"]


def test_render_memo_chops_tool(tmp_path, monkeypatch):
    from stem.ears import synth_hum as Y
    y, _ = Y.vocal_perc(seed=4, pitched=False)
    memo = Y.write(str(tmp_path / "groove.m4a"), y)
    seen = {}

    def fake_exec(tool, args, ctx, _real=registry.execute):
        if tool == "import_audio_clip":
            seen.update(args)
            return {"action_id": "a1", "track_id": "Vocal Chops"}
        return _real(tool, args, ctx)
    monkeypatch.setattr(registry, "execute", fake_exec)
    b = MockBridge()
    b.tempo = 121
    r = TH.render_memo_chops(TH.MemoChopsArgs(memo_path=memo, notes=[
        {"beat": 0, "pitch": 72, "beats": 0.5}, {"beat": 1, "pitch": 75, "beats": 1}]), ToolContext(bridge=b))
    assert r["track_id"] == "Vocal Chops" and r["chops"] == 2 and r["memo_syllables"] > 3
    assert os.path.isfile(seen["path"]) and seen["beat"] == 0 and seen["align_s"] == 0
    bad = TH.render_memo_chops(TH.MemoChopsArgs(memo_path=str(tmp_path / "x.m4a"), notes=[{"beat": 0}]),
                               ToolContext(bridge=b))
    assert "no such file" in bad["error"]


def test_track_from_idea_hit_defaults_to_chops(monkeypatch, tmp_path):
    from stem.ears import synth_hum as Y
    y, _ = Y.vocal_perc(seed=4, pitched=False)
    memo = Y.write(str(tmp_path / "groove.m4a"), y)
    calls = []
    monkeypatch.setattr(TH, "_x", lambda ctx: _surge_fake(calls))
    r = registry.execute("track_from_idea", {"groove_path": memo, "structure": "hit"},
                         ToolContext(bridge=MockBridge()))
    assert not r.get("error") and r["sound"] == "surge" and r["vocal"] == "chops", r
    assert [kw["memo_path"] for t, kw in calls if t == "render_memo_chops"] == [memo]


# ------------------------------------------------------------------ tonal match in auto_mix

def test_auto_mix_tonal_match_moves_toward_the_reference(tmp_path, monkeypatch):
    monkeypatch.setenv("STEM_RENDER_DIR", str(tmp_path / "ears"))
    from test_ears import session
    b, ctx, ids = session()
    registry.execute("add_master_chain", {"drive_db": 2, "air_db": 2}, ctx)
    # a target much darker than the mock mix: the match should cut the top
    dark, sr = _noise(-6.0)
    tgt = R.build_target([R.profile(dark, sr)], name="dark")
    p = tmp_path / "dark.json"
    p.write_text(json.dumps(tgt))
    r = registry.execute("auto_mix", {"start_beat": 0, "end_beat": 16, "max_rounds": 1,
                                      "reference": str(p)}, ctx)
    assert "error" not in r, r
    t = r["tonal"]
    assert t["moves"] and t["before"]["tonal_db"] > 0
    if t.get("kept"):
        assert t["after"]["tonal_db"] < t["before"]["tonal_db"]
        assert r["undo"]["available"]
    else:
        assert "taken back" in t["note"] or "limiter" in t["note"]
