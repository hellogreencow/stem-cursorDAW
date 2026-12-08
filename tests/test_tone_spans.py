"""v4 (2026-11-06): source tone over more than one stretch (a part that
plays only in drop 1), the role cap as a part's whole cut, and tonal_spans."""
import numpy as np
import pytest

from stem.ears import reference as R
from stem.tools import ears as E

from .test_source_tone import SR, noise, tone, _target, _powers


def test_pool_powers_weights_by_duration_and_counts_absence_as_silence():
    a = {"Lead": [2.0, 4.0]}
    b = {"Lead": [0.0, 0.0], "Keys": [3.0, 6.0]}
    p = R.pool_powers([(a, 1.0), (b, 3.0)])
    assert p["Lead"] == pytest.approx([0.5, 1.0])
    assert p["Keys"] == pytest.approx([2.25, 4.5])
    assert R.pool_powers([]) == {}


def test_a_part_silent_in_the_main_stretch_is_cut_once_pooled():
    tg = _target()
    prof = {"curve_db": [-15.0] * len(R.CENTRES)}
    for i, c in enumerate(R.CENTRES):
        if 315 <= c <= 800:
            prof["curve_db"][i] = -9.0           # low-mids +6 dB over
    drop2 = _powers(Lead={"lowmid": 2.0})
    drop1 = _powers(Lead={"lowmid": 2.0}, Keys={"lowmid": 6.0})
    roles = {"Lead": "lead", "Keys": "keys"}
    alone = R.source_moves(drop2, prof, tg, roles)
    assert [m["track"] for m in alone] == ["Lead"]
    pooled = R.source_moves(R.pool_powers([(drop2, 30.0), (drop1, 30.0)]), prof, tg, roles)
    assert pooled[0]["track"] == "Keys" and pooled[0]["region"] == "lowmid"
    assert pooled[0]["cap_db"] == -6.0 and pooled[0]["gain_db"] >= -6.0


def _fake_eq(old_gain, old_freq=500):
    calls = []
    def add(args, ctx):
        calls.append(args)
        return {"bands": [{"section": "M", "replaced": {"Frequency M": old_freq, "Gain M": old_gain}}],
                "action_id": f"a{len(calls)}"}
    return add, calls


def test_the_cap_is_the_parts_whole_cut_in_the_region(monkeypatch):
    add, calls = _fake_eq(-6.0, 45)
    monkeypatch.setattr(E, "_run_add_eq", add)
    mv = {"kind": "low_shelf", "freq_hz": 45.0, "gain_db": -6.0, "cap_db": -6.0}
    r, g = E._eq_cut(None, "Drums", mv)
    assert g == -6.0 and calls[-1]["bands"][0]["gain_db"] == -6.0   # not -12: the kick keeps its fundamental
    add, calls = _fake_eq(-1.7, 45)
    monkeypatch.setattr(E, "_run_add_eq", add)
    r, g = E._eq_cut(None, "Bass", dict(mv, gain_db=-3.0))
    assert g == -4.7
    add, calls = _fake_eq(-4.0, 500)
    monkeypatch.setattr(E, "_run_add_eq", add)
    r, g = E._eq_cut(None, "Keys", {"kind": "bell", "freq_hz": 500.0, "gain_db": -5.0, "cap_db": -6.0})
    assert g == -6.0
    # a cut already deeper than the cap (baked by hand) is left as it was, never made shallower
    add, calls = _fake_eq(-9.0, 500)
    monkeypatch.setattr(E, "_run_add_eq", add)
    r, g = E._eq_cut(None, "Lead", {"kind": "bell", "freq_hz": 500.0, "gain_db": -2.0, "cap_db": -3.0})
    assert g == -9.0


def test_tonal_spans_are_listened_to_and_pooled(monkeypatch, tmp_path):
    import soundfile as sf
    from scipy import signal
    mud = signal.sosfilt(signal.butter(4, [300, 800], "bandpass", fs=SR, output="sos"), noise(4.0), axis=0) * 4
    f1, f2 = tmp_path / "drop2.wav", tmp_path / "drop1.wav"
    sf.write(str(f1), noise(4.0) * 0.5, SR, subtype="FLOAT")
    sf.write(str(f2), noise(4.0) * 0.5 + mud, SR, subtype="FLOAT")
    pw_keys, _ = R.band_power(mud, SR)
    pw_lead, _ = R.band_power(noise(4.0) * 0.5, SR)
    main = {"files": {"mix": str(f1)}, "range_beats": [208, 272],
            "tracks": {"Lead": {"audible": True, "band_pow": pw_lead}, "Keys": {"audible": False}}}
    listens, renders, eqs = [], [], []

    def fake_listen(ctx, s0, s1, *a, **k):
        listens.append((s0, s1, k.get("tag")))
        if k.get("tag", "").startswith("tone_span"):
            return {"files": {"mix": str(f2)}, "range_beats": [s0, s1],
                    "tracks": {"Lead": {"audible": True, "band_pow": pw_lead},
                               "Keys": {"audible": True, "band_pow": pw_keys}}}
        return {"files": {"mix": str(f1)}, "findings": [], "score": 0.0}

    class B:
        def render_audio(self, s0, s1, folder, name):
            renders.append((s0, s1, name))
            return {"file": str(f2)}

    class Ctx:
        bridge = B()
    monkeypatch.setattr(E, "do_listen", fake_listen)
    monkeypatch.setattr(E, "_run_add_eq", lambda args, ctx: eqs.append(args) or
                        {"bands": [{"section": "M", "replaced": {}}], "action_id": "x"})
    monkeypatch.setattr(E, "render_dir", lambda folder: tmp_path)
    a = E.AutoMixArgs(start_beat=208, end_beat=272, reference="house_drop", tonal_spans=[[80, 144]],
                      roles={"Lead": "lead", "Keys": "keys"})
    out, rep2 = E.source_tone(Ctx(), a, main, {}, 304)
    assert listens[0] == (80, 144, "tone_span0")
    assert out["spans_beats"] == [[208, 272], [80, 144]]
    assert any(m["track"] == "Keys" and m["region"] == "lowmid" for m in out["moves"])
    assert renders == [(80, 144, "tone_span0_after")]
    assert "after" in out


def test_tonal_spans_are_checked():
    with pytest.raises(Exception):
        E.AutoMixArgs(start_beat=0, end_beat=8, tonal_spans=[[10, 4]])
    assert E.AutoMixArgs(start_beat=0, end_beat=8).tonal_spans is None


def test_region_carriers_name_the_parts_over_a_region():
    tg = _target()
    prof = {"curve_db": [-15.0] * len(R.CENTRES)}
    for i, c in enumerate(R.CENTRES):
        if 8000 <= c <= 16000:
            prof["curve_db"][i] = -10.0
    pw = _powers(Hats={"air": 6.0}, Lead={"air": 1.0, "lowmid": 5.0}, Drums={"air": 3.0})
    c = R.region_carriers(pw, prof, tg)
    assert set(c) == {"Hats", "Drums"} and "8000-16000" in c["Hats"]


def test_rebalance_does_not_bring_up_a_carrier(monkeypatch, tmp_path):
    import soundfile as sf
    f = tmp_path / "mix.wav"
    bright = noise(4.0) + tone(10000, 4.0, 0.4)
    sf.write(str(f), bright, SR, subtype="FLOAT")
    pw_hats, _ = R.band_power(tone(10000, 4.0, 0.4), SR)
    pw_pad, _ = R.band_power(tone(200, 4.0, 0.05), SR)
    rep = {"files": {"mix": str(f)}, "tracks": {"Hats": {"audible": True, "band_pow": pw_hats},
                                               "Pad": {"audible": True, "band_pow": pw_pad}}}
    fixes = []
    monkeypatch.setattr(E, "_run_add_eq", lambda args, ctx: {"bands": [{"section": "H", "replaced": {}}], "action_id": "x"})
    monkeypatch.setattr(E, "apply_fix", lambda ctx, fx, st, end: fixes.append(fx) or {"calls": [], "note": "did"})
    findings = [{"kind": "balance", "message": "Hats sits low", "fix": {"action": "level", "track": "Hats", "delta_db": 6.0}},
                {"kind": "balance", "message": "Pad sits low", "fix": {"action": "level", "track": "Pad", "delta_db": 2.0}}]
    monkeypatch.setattr(E, "do_listen", lambda ctx, *a, **k: {"files": {"mix": str(f)}, "findings": findings, "score": 1.0})
    a = E.AutoMixArgs(start_beat=0, end_beat=8, reference="house_drop", roles={"Hats": "tops", "Pad": "pad"})
    out, _ = E.source_tone(None, a, rep, {}, 64)
    assert [fx["track"] for fx in fixes] == ["Pad"]
    assert out["held"][0]["finding"] == "Hats sits low"


def test_the_hit_bakes_v4s_keys_cut_and_drive():
    from stem import ideas
    assert {"kind": "bell", "freq_hz": 500, "gain_db": -6, "bandwidth_oct": 1.3} in ideas.HIT_TONE_EQ["Keys"]
    assert ideas.HIT_DRIVE_SURGE["drop"] == 8.9
