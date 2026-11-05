"""Tone at the source (2026-11-05): the reference cutoff, source_moves,
body-level balance, source_tone in auto_mix, the hit's warmer lead pick."""
import math
import numpy as np
import pytest

from stem.ears import reference as R
from stem.ears import critic as C
from stem.tools import ears as E
from stem import ideas, surge as SG

SR = 48000


def noise(sec=2.0, seed=0):
    return np.random.default_rng(seed).standard_normal((int(SR * sec), 2)) * 0.1


def tone(f, sec=2.0, amp=0.3):
    t = np.arange(int(SR * sec)) / SR
    x = amp * np.sin(2 * np.pi * f * t)
    return np.stack([x, x], axis=1)


def test_curve_ignores_content_above_cutoff():
    from scipy import signal
    base = signal.sosfilt(signal.butter(4, 12000, "lowpass", fs=SR, output="sos"), noise(), axis=0)
    fizz = base + tone(18000, amp=0.5)
    a, b = R.curve(base, SR), R.curve(fizz, SR)
    # an 18 kHz tone (above the reference's 16 kHz) neither shows nor dilutes the rest
    assert max(abs(u - v) for u, v in zip(a, b)) < 0.5
    full = R.curve(fizz, SR, cutoff=None)
    assert min(u - v for u, v in zip(full[:20], a[:20])) < -3     # without the cutoff it dilutes everything


def test_top_band_is_clipped_and_distance_reports_cutoff():
    pw, tot = R.band_power(noise(), SR)
    assert len(pw) == len(R.CENTRES) and tot > 0
    i16 = R.CENTRES.index(16000)
    pw_full, _ = R.band_power(noise(), SR, cutoff=None)
    assert pw[i16] < pw_full[i16]          # 16 kHz band stops at 16 kHz
    assert R._sel(12000) == [i for i, c in enumerate(R.CENTRES) if 40 <= c <= 12500]
    tg = R.load_target("house_drop")
    assert tg["cutoff_hz"] == 16000
    prof = {"curve_db": list(tg["mean_db"]), "lufs": tg["lufs"], "crest_db": tg["crest_db"]}
    d = R.distance(prof, tg)
    assert d["tonal_db"] == 0 and d["cutoff_hz"] == 16000


def _target():
    return {"mean_db": [-15.0] * len(R.CENTRES), "std_db": [1.0] * len(R.CENTRES), "cutoff_hz": 16000}


def _powers(**share):
    """band powers per track: share[track] = {region: power}"""
    out = {}
    for t, regs in share.items():
        p = [1e-12] * len(R.CENTRES)
        for reg, v in regs.items():
            lo, hi = R.REGIONS[reg]
            for i, c in enumerate(R.CENTRES):
                if lo <= c <= hi:
                    p[i] = v
        out[t] = p
    return out


def test_source_moves_cut_the_part_that_carries_the_excess():
    tg = _target()
    prof = {"curve_db": [-15.0] * len(R.CENTRES)}
    for i, c in enumerate(R.CENTRES):
        if 8000 <= c <= 16000:
            prof["curve_db"][i] = -9.0            # air +6 dB over
    pw = _powers(Lead={"air": 8.0}, Hats={"air": 2.0}, Drums={"air": 5.0})
    roles = {"Lead": "lead", "Hats": "tops", "Drums": "kick"}
    mv = R.source_moves(pw, prof, tg, roles)
    assert [m["track"] for m in mv] == ["Lead", "Hats"]     # the kick's top (its click) is never cut
    lead = mv[0]
    assert lead["region"] == "air" and lead["kind"] == "high_shelf"
    assert lead["gain_db"] == pytest.approx(-9.0)           # the lead's air cap
    assert -12.0 <= mv[1]["gain_db"] < 0
    assert all(m["gain_db"] < 0 for m in mv)


def test_source_moves_stop_when_the_region_is_satisfied_and_never_boost():
    tg = _target()
    prof = {"curve_db": [-15.0] * len(R.CENTRES)}
    for i, c in enumerate(R.CENTRES):
        if 1000 <= c <= 3150:
            prof["curve_db"][i] = -13.0            # presence +2 dB
        if 40 <= c <= 50:
            prof["curve_db"][i] = -25.0            # sub 10 dB under: left alone
    pw = _powers(Lead={"presence": 10.0, "sub": 0.0}, Keys={"presence": 1.0}, Drums={"sub": 9.0})
    mv = R.source_moves(pw, prof, tg, {"Lead": "lead", "Keys": "keys", "Drums": "kick"})
    assert [m["track"] for m in mv] == ["Lead"]
    want = 10 * math.log10(1 - (11.0 * (1 - 10 ** (-0.8 * 2 / 10))) / 10.0)
    assert mv[0]["gain_db"] == pytest.approx(round(want, 1))
    assert R.source_moves(pw, prof, tg, {"Lead": "lead"}, min_gap=3) == []


def test_body_lufs_ignores_the_top_end():
    lo, hi = tone(300), tone(8000)
    assert abs(E.body_lufs(lo, SR) - E._track_metrics(lo, SR)["integrated_lufs"]) < 1.0
    assert E.body_lufs(hi, SR) < E._track_metrics(hi, SR)["integrated_lufs"] - 30
    m = E._track_metrics(lo, SR)
    assert len(m["band_pow"]) == len(R.CENTRES) and "body_lufs" in m


def _rep(lead_int, lead_body):
    t = lambda il, bl: {"integrated_lufs": il, "body_lufs": bl, "audible": True}
    return {"mix": {"integrated_lufs": -10.0, "true_peak_dbtp": -1.5, "crest_db": 10},
            "tracks": {"Drums": t(-12.0, -12.0), "Lead": t(lead_int, lead_body)},
            "roles": {"Drums": "kick", "Lead": "lead"}, "masking": [], "names": {}}


def test_hit_balance_measures_level_below_2k():
    # a lead whose fizz makes it read loud (integrated) but whose body is low
    f = [x for x in C.critique(_rep(-12.0, -18.0), "hit") if x["kind"] == "balance"]
    assert f and f[0]["fix"]["delta_db"] > 0           # brought up in level
    # its top end cut (integrated drops) but body unchanged: no fight
    f2 = [x for x in C.critique(_rep(-15.0, -14.0), "hit") if x["kind"] == "balance"]
    assert not f2


def test_eq_cut_adds_to_a_cut_already_there(monkeypatch):
    calls = []
    def fake_add_eq(args, ctx):
        calls.append(args)
        return {"track_id": args["track_id"], "bands": [{"section": "H", "replaced": {"Frequency H": 9000, "Gain H": -3.0}}],
                "action_id": f"a{len(calls)}"}
    monkeypatch.setattr(E, "_run_add_eq", fake_add_eq)
    r, g = E._eq_cut(None, "Lead", {"kind": "high_shelf", "freq_hz": 8000.0, "gain_db": -6.0})
    assert g == -9.0 and calls[-1]["bands"][0]["gain_db"] == -9.0 and len(calls) == 2


def test_source_tone_applies_cuts_then_rebalances(monkeypatch, tmp_path):
    import soundfile as sf
    from scipy import signal
    bright = noise(4.0) + tone(10000, 4.0, 0.4)
    f = tmp_path / "mix.wav"
    sf.write(str(f), bright, SR, subtype="FLOAT")
    pw_lead, _ = R.band_power(tone(10000, 4.0, 0.4), SR)
    pw_keys, _ = R.band_power(signal.sosfilt(signal.butter(4, 2000, "lowpass", fs=SR, output="sos"), noise(4.0), axis=0), SR)
    rep = {"files": {"mix": str(f)}, "tracks": {"Lead": {"audible": True, "band_pow": pw_lead},
                                               "Keys": {"audible": True, "band_pow": pw_keys}}}
    eqs, listens = [], []
    monkeypatch.setattr(E, "_run_add_eq", lambda args, ctx: eqs.append(args) or {"bands": [{"section": "H", "replaced": {}}], "action_id": "x"})
    def fake_listen(ctx, *a, **k):
        listens.append(k.get("tag"))
        return {"files": {"mix": str(f)}, "findings": [], "score": 0.0}
    monkeypatch.setattr(E, "do_listen", fake_listen)
    a = E.AutoMixArgs(start_beat=0, end_beat=8, reference="house_drop", roles={"Lead": "lead", "Keys": "keys"})
    out, rep2 = E.source_tone(None, a, rep, {}, 64)
    assert any(m["track"] == "Lead" and m["region"] == "air" for m in out["moves"])
    assert all(e["bands"][0]["gain_db"] < 0 for e in eqs)
    assert listens == ["source_tone"] and rep2 is not None
    assert "regions_before" in out and "after" in out


def test_auto_mix_args_tone_switches():
    a = E.AutoMixArgs(start_beat=0, end_beat=8)
    assert a.tonal_source is True and a.tonal_master is True


def test_hit_prefers_the_warm_pluck():
    have = {SG.preset_label("pluck_lead", p) for p, _ in SG.ROLE_PATCHES["pluck_lead"]}
    assert SG.pick("pluck_lead", have, prefer=ideas.HIT_SURGE_PREFER["lead"])[1] == SG.preset_label("pluck_lead", "Plucks/Nice Pluck 1")
    assert SG.pick("pluck_lead", have)[1] == SG.preset_label("pluck_lead", "Plucks/Nice Pluck 3")
    assert SG.pick("pluck_lead", {SG.preset_label("pluck_lead", "Plucks/Saw Pluck")}, prefer="Plucks/Nice Pluck 1")[1] \
        == SG.preset_label("pluck_lead", "Plucks/Saw Pluck")


def test_a_part_without_body_is_balanced_on_its_whole_loudness():
    # hats: nothing under 2 kHz; their body reads -70 but they are at -19 LU
    t = lambda il, bl: {"integrated_lufs": il, "body_lufs": bl, "audible": True}
    rep = {"mix": {"integrated_lufs": -10.0, "true_peak_dbtp": -1.5, "crest_db": 10},
           "tracks": {"Drums": t(-12.0, -12.0), "Hats": t(-19.0, -70.0)},
           "roles": {"Drums": "kick", "Hats": "tops"}, "masking": [], "names": {}}
    assert not [x for x in C.critique(rep, "hit") if x["kind"] == "balance"]
