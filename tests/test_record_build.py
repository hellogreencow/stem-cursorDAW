"""Build-video tooling (stem/buildvideo.py, scripts/record_build.py): the
pure parts. Mock only: no Ardour, no display, no ffmpeg run. On 2026-11-09 the
captions this code writes from the 2026-11-08 recording's real trace were
byte-identical to the stem_dark_build.mp4 captions (NOTES.md, "Build video")."""
import importlib.util
import json
import os
import xml.dom.minidom

import pytest

from stem import buildvideo as BV

HERE = os.path.dirname(__file__)


def _rb():
    spec = importlib.util.spec_from_file_location("record_build", os.path.join(HERE, "..", "scripts", "record_build.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _trace():
    """A small memo_to_track run: tracks, drums, bass, chords, hook, master,
    then auto_mix, the punch EQ, loudness and save."""
    tr, t = [{"t": 1000.0, "kind": "start", "args": ["/x/memo.m4a", "/y/out.mp3", "--structure", "hit",
                                                     "--render-dir", "/r", "--host-prefix", "/srv/c9"]}], 1001.0

    def call(tool, secs=0.5, top=False, **args):
        nonlocal t
        tr.append({"t": t, "kind": "begin", "tool": tool, "top": top})
        t += secs
        tr.append({"t": t, "kind": "call", "tool": tool, "top": top, "args": args, "secs": secs, "ok": True})
        t += 0.1
    tr.append({"t": t, "kind": "begin", "tool": "track_from_idea", "top": True})
    t += 0.5
    call("create_midi_track", name="Drums")
    call("create_midi_track", name="Bass")
    call("insert_midi_notes", track_id="Drums", notes="<64>")
    call("insert_midi_notes", track_id="Bass", notes="<32>")
    call("add_send", track_id="Bass")
    call("insert_chords", track_id="Keys", chords="<4>")
    call("render_memo_chops", track_id="Vocal Chops")
    call("add_master_chain")
    tr.append({"t": t, "kind": "call", "tool": "track_from_idea", "top": True, "args": {}, "secs": t - 1001.0, "ok": True})
    t += 0.2
    call("auto_mix", secs=60.0, top=True, reference="house_drop")
    call("add_eq", top=True, track_id="Sub")
    call("write_automation", top=True, track_id="Master")
    call("save_session", top=True)
    tr.append({"t": t + 5, "kind": "done", "rc": 0})
    return tr


# ------------------------------------------------------------- captions

def test_stage_labels_name_each_stage_in_order():
    labs = [s for _, _, s, _ in BV.stage_labels(_trace())]
    C = BV.DEFAULT_CAPTIONS
    assert labs == [C["setup"], C["setup"], C["drums"], C["bass"], C["mix"], C["chords"], C["hook"], C["master"],
                    C["listen"], C["punch"], C["loudness"], C["export"]]


def test_caption_overrides_reach_the_labels():
    caps = dict(BV.DEFAULT_CAPTIONS, chords="Dm9 – Gm9")
    assert "Dm9 – Gm9" in [s for _, _, s, _ in BV.stage_labels(_trace(), caps)]


def test_out_time_maps_wall_time_onto_the_cut():
    segs = [(10.0, 20.0, 5.0), (20.0, 80.0, 6.0)]
    assert BV.out_time(9.0, segs, 4.0) is None
    assert BV.out_time(10.0, segs, 4.0) == 4.0
    assert BV.out_time(15.0, segs, 4.0) == pytest.approx(6.5)
    assert BV.out_time(50.0, segs, 4.0) == pytest.approx(4.0 + 5.0 + 3.0)
    assert BV.out_time(81.0, segs, 4.0) is None
    assert BV.speeds(segs) == [2.0, 10.0]


def test_merge_stages_joins_repeats_and_swallows_flicker():
    spans = [(4, 6, "a"), (6, 6.3, "b"), (6.3, 8, "a"), (8, 10, "c"), (10, 12, "c")]
    assert BV.merge_stages(spans) == [(4, 8, "a"), (8, 12, "c")]


def test_caption_timeline_is_ordered_and_inside_the_build():
    tr = _trace()
    segs = BV.cut_segments(BV.trace_marks(tr))
    tl = BV.caption_timeline(BV.stage_labels(tr), segs, 4.0)
    build_end = 4.0 + sum(n for _, _, n in segs)
    assert tl[0][0] >= 4.0 and tl[-1][1] <= build_end
    assert all(a < b for a, b, _ in tl)
    assert all(tl[i][1] <= tl[i + 1][0] + 1e-9 for i in range(len(tl) - 1))
    assert all(tl[i][2] != tl[i + 1][2] for i in range(len(tl) - 1))


def test_captions_ass_has_every_layer():
    tr = _trace()
    segs = BV.cut_segments(BV.trace_marks(tr))
    ass = BV.captions_ass(tr, segs, 4.0, 12.0, "the drop · 0:39", "out.mp3")
    assert ass.startswith("[Script Info]") and ass.endswith("\n")
    ev = [l for l in ass.splitlines() if l.startswith("Dialogue:")]
    assert ev[0].startswith("Dialogue: 0,0:00:00.00,0:00:04.00,Title,")
    assert any(",Panel,," in l and "python scripts/memo_to_track.py memo.m4a out.mp3 --structure hit" in l for l in ev)
    assert not any("/srv/c9" in l for l in ev)                 # chroot-only flags never shown
    st = [l for l in ev if ",Status,," in l]
    assert "stock Ardour 9.8 · live · ×" in st[0] and st[-1].endswith(",out.mp3")
    assert ev[-2] == "Dialogue: 0,0:00:38.00,0:00:50.00,Big,,0,0,0,,the drop · 0:39"
    assert BV.DEFAULT_CAPTIONS["drop"] + " · " + BV.mmss(80 * 60 / 123) == "the drop · 0:39"


def test_ts_and_dialogue_format():
    assert BV.ts(0) == "0:00:00.00" and BV.ts(-1) == "0:00:00.00"
    assert BV.ts(61.257) == "0:01:01.26" and BV.ts(3725.5) == "1:02:05.50"
    assert BV.dialogue(1, 2, "Big", "x") == "Dialogue: 0,0:00:01.00,0:00:02.00,Big,,0,0,0,,x"


def test_command_caption_drops_paths_and_box_flags():
    c = BV.command_caption(["/a/b/memo.m4a", "/c/song.mp3", "--mood", "dark", "--clip", "/c/clip.mp3",
                            "--render-dir", "/r", "--host-prefix", "/srv/c9", "--drop-lufs", "-10.3"])
    assert c == "python scripts/memo_to_track.py memo.m4a song.mp3 --mood dark --drop-lufs -10.3"


def test_panel_text_keeps_only_readable_args():
    e = {"tool": "add_eq", "args": {"track_id": "Sub", "bands": "<1>", "preset": "x"}}
    assert BV.panel_text(e) == "add_eq(track_id=Sub, preset=x)"


# ------------------------------------------------------------------ sync

def test_view_switches_follow_the_camera_rules():
    tr = [{"t": 1, "kind": "begin", "tool": "create_midi_track"}, {"t": 2, "kind": "begin", "tool": "insert_midi_notes"},
          {"t": 3, "kind": "begin", "tool": "add_send"}, {"t": 4, "kind": "begin", "tool": "add_eq"},
          {"t": 5, "kind": "begin", "tool": "listen"}, {"t": 6, "kind": "begin", "tool": "insert_chords"},
          {"t": 7, "kind": "call", "tool": "add_send"}]
    assert BV.view_switches(tr) == [1, 3, 6]


def test_frame_spikes_and_offset_estimate():
    fps = 4
    diffs = [0.0] * 300
    # video frame 0 at wall t_start + 1.5; each switch shows on screen 0.5 s later
    t_start, switches = 100.0, [101.0, 110.0, 130.0, 150.0]
    for s in switches[1:]:
        diffs[int((s + 0.5 - (t_start + 1.5)) * fps) - 1] = 40.0
    diffs[250] = 30.0                                   # an unrelated change, far from any switch
    spikes = BV.frame_spikes(diffs, fps)
    assert spikes == [9.0, 29.0, 49.0, 251 / 4]
    r = BV.estimate_offset(switches, spikes, t_start)
    assert r["matched"] == 3 and r["source"] == "view switches"
    assert r["wall0"] == pytest.approx(t_start + 1.0 + 0.15)   # the switch's wall time at video 0, plus settle
    assert r["spread"] == pytest.approx(0.0)


def test_offset_falls_back_to_the_recorder_start_or_says_why():
    r = BV.estimate_offset([1.0, 50.0], [], 0.0, fallback=-2.0)
    assert r == {"wall0": -2.0, "matched": 0, "of": 1, "spread": None, "source": "recorder start"}
    with pytest.raises(ValueError):
        BV.estimate_offset([1.0, 50.0], [], 0.0)


# -------------------------------------------------------------- cut list

def test_cut_segments_and_marks():
    m = BV.trace_marks(_trace())
    assert m["auto_mix"] and m["first_track"] > m["start"] and m["tfi"] < m["am1"] < m["done"]
    segs = BV.cut_segments(m)
    assert [n for _, _, n in segs] == [22.0, 7.5, 4.5]
    assert segs[0][1] == segs[1][0] and segs[1][1] == segs[2][0]
    with pytest.raises(ValueError):
        BV.cut_segments(dict(m, am1=m["tfi"] - 5))


def test_trace_without_track_from_idea_is_refused():
    with pytest.raises(ValueError):
        BV.trace_marks([{"t": 0, "kind": "start"}, {"t": 1, "kind": "done"}])


def test_cut_plan_commands_line_up_with_the_video():
    tr = _trace()
    wall0 = 995.0
    p = BV.cut_plan(tr, "/w/rec.mp4", "/w/play.mp4", 0.6, wall0, "/w", warp=False)
    assert len(p["commands"]) == len(p["parts"]) == 5
    assert p["parts"][0] == "/w/vseg0.mp4" and p["parts"][-1] == "/w/vseg4.mp4"
    c0, c1, c4 = p["commands"][0], p["commands"][1], p["commands"][-1]
    assert c0[c0.index("-ss") + 1] == "0.500" and c0[c0.index("-i") + 1] == "/w/rec.mp4"
    a, b, n = p["segments"][0]
    assert float(c1[c1.index("-ss") + 1]) == pytest.approx(a - wall0, abs=1e-3)
    # (b - a) s of input (+ one frame) read for n s of output at (b-a)/n speed
    assert c1.index("-t") < c1.index("-i") and float(c1[c1.index("-t") + 1]) == pytest.approx(b - a + 1 / 24, abs=1e-3)
    assert int(c1[c1.index("-frames:v") + 1]) == round(n * 24)
    assert c4[c4.index("-i") + 1] == "/w/play.mp4" and c4[c4.index("-ss") + 1] == "0.600"
    assert p["end"] == pytest.approx(p["build_end"] + 12.0) and p["build_end"] == pytest.approx(4.0 + 34.0)


# --------------------------------------------------------- ffmpeg commands

def test_x11grab_cmd_ends_itself():
    c = BV.x11grab_cmd(":91", "/h/rec.ts", 1500, fps=6)
    assert c[:2] == ["ffmpeg", "-loglevel"] and c[c.index("-f") + 1] == "x11grab"
    assert c[c.index("-i") + 1] == ":91" and c[c.index("-t") + 1] == "1500" and c[-1] == "/h/rec.ts"
    assert c[c.index("-framerate") + 1] == "6"


def test_in_root_wraps_timeout_and_chroot():
    assert BV.in_root(["ffmpeg"]) == ["ffmpeg"]
    assert BV.in_root(["ffmpeg"], timeout_s=30.7) == ["timeout", "-k", "5", "30", "ffmpeg"]
    assert BV.in_root(["ffmpeg"], "/srv/c9", "1000:1000", 60) == \
        ["sudo", "chroot", "--userspec=1000:1000", "/srv/c9", "timeout", "-k", "5", "60", "ffmpeg"]


def test_segment_cmd_speeds_up_and_scales():
    c = BV.segment_cmd("/r.mp4", 12.3456, 7.5, "/o.mp4", speed=8.0)
    assert c[c.index("-ss") + 1] == "12.346"
    # the input is read for out * speed (+ one frame); the output is out_s of whole frames
    assert c.index("-t") < c.index("-i") and c[c.index("-t") + 1] == "60.042"
    assert c[c.index("-frames:v") + 1] == "180"
    vf = c[c.index("-vf") + 1]
    assert vf.startswith("setpts=(PTS-STARTPTS)/8.0,fps=24,scale=1280:720") and "-an" in c


def test_concat_and_audio_graph():
    assert BV.concat_list(["/a.mp4", "/b.mp4"]) == "file '/a.mp4'\nfile '/b.mp4'\n"
    assert BV.concat_cmd("/l.txt", "/o.mp4")[-1] == "/o.mp4"
    g = BV.audio_graph(4.0, 38.0, 39.0)
    assert "[1:a]atrim=0:4.0,afade=t=out:st=3.4" in g
    assert "[2:a]atrim=37.0:49.0" in g and "atrim=0:34.0[z]" in g and g.endswith("concat=n=3:v=0:a=1[a]")


def test_final_cmd_maps_audio_and_escapes_the_subtitle_path():
    c = BV.final_cmd("/v.mp4", "/m.m4a", "/s.mp3", "/w/a:b's.ass", "/o.mp4", 4.0, 38.0, 50.0, 39.0)
    assert [c[i + 1] for i, x in enumerate(c) if x == "-i"] == ["/v.mp4", "/m.m4a", "/s.mp3"]
    assert c[c.index("-vf") + 1] == "ass=/w/a\\:b\\'s.ass"
    assert c[c.index("-t") + 1] == "50.00" and c[-1] == "/o.mp4" and "+faststart" in c


# --------------------------------------------------------- headless Ardour

def test_seed_files_are_valid_xml_and_autostart_the_dummy_engine():
    f = BV.seed_files(9)
    assert set(f) == {".a9", "instant.xml", "config", "export/stem_real_level.preset"}
    for k in ("instant.xml", "config", "export/stem_real_level.preset"):
        xml.dom.minidom.parseString(f[k])
    assert 'name="try-autostart-engine" value="1"' in f["config"] and 'backend="None (Dummy)"' in f["config"]
    assert ".a8" in BV.seed_files(8)


def test_run_ardour_sh_and_popups():
    sh = BV.run_ardour_sh()
    assert sh.startswith("#!/bin/bash") and "Xvfb :$disp -screen 0 1920x1080x24" in sh and 'exec ${ARDOUR:-/usr/bin/ardour} "$@"' in sh
    assert BV.is_popup("Surge XT") and BV.is_popup("ACE EQ")
    assert not any(BV.is_popup(n) for n in ("", "Editor: oli_dark", "Mixer: oli_dark", "Ardour 9.8", "Recorder"))


# ------------------------------------------------------------------- CLI

def test_record_dry_run_plan_and_memo_args_after_dashdash(capsys, tmp_path):
    rb = _rb()
    rc = rb.main(["record", "--dry-run", "--workdir", str(tmp_path), "--root", "/srv/c9", "--home", "/h/h9",
                  "--session", "/h/sess/x", "--python", "/v/python", "--",
                  "memo.m4a", "out.mp3", "--structure", "hit", "--mood", "dark"])
    assert rc == 0
    plan = json.loads(capsys.readouterr().out)
    d = plan["drive"]
    assert d[:3] == ["sudo", "-u", "#1000"] and "HOME=/srv/c9/h/h9" in d and "STEM_NO_BRIDGE_INSTALL=1" in d
    assert d[d.index("drive") + 1:d.index("--", d.index("drive"))] == ["--display", "91", "--root", "/srv/c9",
                                                                      "--trace", str(tmp_path / "trace.jsonl")]
    assert d[d.index("--", d.index("drive")) + 1:] == ["memo.m4a", "out.mp3", "--structure", "hit", "--mood", "dark"]
    assert plan["record"][plan["record"].index("-i") + 1] == ":91"


def test_drive_parses_memo_args():
    rb = _rb()
    a = rb.build_parser().parse_args(["drive", "--display", "91", "--trace", "/t", "--", "m.m4a", "o.mp3", "--auto-mix"])
    assert a.memo_args == ["m.m4a", "o.mp3", "--auto-mix"] and a.root is None


def test_host_path_and_clicks():
    rb = _rb()
    assert rb.host_path("/srv/c9", "/home/user/x") == "/srv/c9/home/user/x" and rb.host_path(None, "/a") == "/a"
    assert rb.parse_clicks("1,2,0.5;3,4,1") == [(1, 2, 0.5), (3, 4, 1.0)] and rb.parse_clicks("") == []
    assert len(rb.parse_clicks(rb.DEFAULT_CLICKS)) == 4
    assert rb.xdo_cmd("/srv/c9", 91, "key", "Escape") == ["sudo", "chroot", "/srv/c9", "env", "DISPLAY=:91", "xdotool", "key", "Escape"]
    assert rb.xdo_cmd(None, 5, "key", "x")[:2] == ["env", "DISPLAY=:5"]


def test_traced_execute_marks_nested_calls_and_moves_the_camera():
    rb = _rb()
    marks, acts, clock = [], [], iter(range(100))

    def mark(kind, **kw):
        marks.append((kind, kw))

    def real(tool, kw, c):
        if tool == "track_from_idea":
            ex("create_midi_track", {"name": "Bass"}, c)
            ex("add_send", {"track_id": "Bass", "bands": [1, 2]}, c)
            return {"ok": True}
        return {"error": "nope"} if tool == "add_send" else {"ok": True}
    cam = rb.Camera(lambda *n: acts.append(n), mark)
    ex = rb.traced(real, mark, cam, clock=lambda: float(next(clock)))
    ex("track_from_idea", {}, None)
    calls = [kw for k, kw in marks if k == "call"]
    assert [(c["tool"], c["top"], c["ok"]) for c in calls] == [
        ("create_midi_track", False, True), ("add_send", False, False), ("track_from_idea", True, True)]
    assert calls[1]["args"] == {"track_id": "Bass", "bands": "<2>"}
    assert [a[0] for a in acts] == [("Common", "show-editor"), ("Common", "show-mixer")]
    assert cam.view == "mixer"


def test_eval_wrapper_ships_beside_the_script():
    lua = open(os.path.join(HERE, "..", "scripts", "record_build_eval.lua")).read()
    assert 'loadfile (dir .. "/repo_bridge_impl.lua")' in lua and 'dir .. "/eval.out"' in lua and "impl ()" in lua


# ------------------------------------------------ 2026-11-11: deep build

def _deep_trace(mix_secs=0.0):
    tr, t = [{"t": 1000.0, "kind": "start", "args": ["/x/memo.m4a", "/y/out.mp3", "--structure", "hit",
                                                     "--mood", "deep", "--auto-mix"]}], 1001.0

    def call(tool, secs=0.5, top=False, **args):
        nonlocal t
        tr.append({"t": t, "kind": "begin", "tool": tool, "top": top})
        t += secs
        tr.append({"t": t, "kind": "call", "tool": tool, "top": top, "args": args, "secs": secs, "ok": True})
        t += 0.1
    tr.append({"t": t, "kind": "begin", "tool": "track_from_idea", "top": True})
    t += 0.5
    call("set_tempo", bpm=122.0)
    call("create_midi_track", name="Bass", preset="Basses/Sub 3")
    call("create_midi_track", name="Chords", preset="Pads/MKS-70 Warm Pad")
    call("create_midi_track", name="Hook", preset="Leads/Owl")
    call("insert_midi_notes", track_id="Drums", notes="<64>")
    call("insert_midi_notes", track_id="Shaker", notes="<64>")
    call("insert_midi_notes", track_id="Bass", notes="<32>")
    call("insert_midi_notes", track_id="Chords", notes="<16>")
    call("insert_midi_notes", track_id="Hook", notes="<12>")
    if mix_secs:
        call("add_send", secs=mix_secs, tracks=["Chords"], bus_id="Reverb")
    tr.append({"t": t, "kind": "call", "tool": "track_from_idea", "top": True, "args": {}, "secs": t - 1001.0, "ok": True})
    tr.append({"t": t + 5, "kind": "done", "rc": 0})
    return tr


def test_trace_mood_and_bpm():
    assert BV.trace_mood(_deep_trace()) == "deep"
    assert BV.trace_mood(_trace()) is None
    assert BV.trace_mood([{"kind": "start", "args": ["--mood=dark"]}]) == "dark"
    assert BV.trace_bpm(_deep_trace()) == 122.0
    assert BV.trace_bpm(_trace()) is None


def test_deep_captions_name_the_presets_the_run_loaded():
    caps = BV.captions_for(_deep_trace())
    assert caps["setup"] == BV.DEEP_CAPTIONS["setup"]
    assert caps["bass"].endswith(": Sub 3") and caps["hook"] == "one slow hook: Owl"
    assert "MKS-70 Warm Pad" in caps["chords"]
    # the dark run keeps the dark captions, overrides still win
    assert BV.captions_for(_trace()) == BV.DEFAULT_CAPTIONS
    assert BV.captions_for(_deep_trace(), {"title": "T"})["title"] == "T"


def test_fill_presets_drops_a_missing_track_tail():
    caps = BV.fill_presets({"hook": "one slow hook: {Hook}", "x": "plain"}, [])
    assert caps == {"hook": "one slow hook", "x": "plain"}


def test_deep_stages_cover_shaker_pad_and_hook_notes():
    caps = BV.captions_for(_deep_trace())
    labs = {e["args"].get("track_id"): s for _, _, s, e in BV.stage_labels(_deep_trace(), caps)
            if e["tool"] == "insert_midi_notes"}
    assert labs["Shaker"] == labs["Drums"] == caps["drums"]
    assert labs["Chords"] == caps["chords"] and labs["Hook"] == caps["hook"] and labs["Bass"] == caps["bass"]


def test_song_bpm_prefers_the_flag_then_the_trace():
    rb = _rb()
    assert rb.song_bpm(None, _deep_trace()) == 122.0
    assert rb.song_bpm(124, _deep_trace()) == 124.0
    assert rb.song_bpm(None, _trace()) == 123.0


def test_offset_from_the_first_live_run_2026_11_11():
    """The real numbers: switches (s after the recorder's Popen) and the
    video's full-frame changes. The driver's start mark came 4.2 s after the
    recorder; the old rule matched 2 of 10 by accident, 5.6 s late."""
    r0 = 1000.0
    sw = [r0 + x for x in (7.5, 29.8, 32.8, 36.2, 48.8, 52.5, 72.0, 106.7, 136.2, 167.1, 220.6)]
    spikes = [29.5, 32.2, 36.0, 48.2, 52.2, 71.5, 106.5, 135.8, 166.8, 220.0]
    r = BV.estimate_offset(sw, spikes, r0 + 4.2, fallback=r0)
    assert r["matched"] == 10 and r["of"] == 10 and r["source"] == "view switches"
    assert r["wall0"] - r0 == pytest.approx(0.35 + 0.15, abs=0.06)
    assert r["spread"] < 0.5
    # without the recorder's start time the prior is the driver's start + lag: still found
    assert BV.estimate_offset(sw, spikes, r0 + 4.2)["matched"] == 10


def test_offset_ignores_a_lone_coincidence():
    r = BV.estimate_offset([0.0, 10.0, 20.0, 30.0], [3.0], 0.0, fallback=1.0)
    assert r["source"] == "recorder start" and r["matched"] == 1


def test_clamp_segments_keep_the_cut_inside_the_recording():
    segs = [(10.0, 50.0, 22.0), (50.0, 200.0, 7.5), (200.0, 266.0, 4.5)]
    out, lost = BV.clamp_segments(segs, wall0=0.5, rec_seconds=261.75)
    assert out[:2] == segs[:2] and out[2] == (200.0, pytest.approx(262.0), 4.5)
    assert lost == pytest.approx(4.0)
    assert BV.clamp_segments(segs, 0.5, None) == (segs, 0.0)
    with pytest.raises(ValueError):
        BV.clamp_segments(segs, 0.5, 100.0)


def test_cut_plan_reports_what_the_recording_lost():
    tr = _trace()
    m = BV.trace_marks(tr)
    plan = BV.cut_plan(tr, "rec.mp4", "play.mp4", 0.6, m["start"], "/w", rec_seconds=m["done"] - m["start"] - 2.0)
    assert plan["lost_s"] == pytest.approx(3.0 + 0.25, abs=0.01)
    assert BV.cut_plan(tr, "rec.mp4", "play.mp4", 0.6, m["start"], "/w")["lost_s"] == 0.0


def test_stop_recorder_hits_ffmpeg_not_its_timeout_wrapper():
    import re
    rb = _rb()
    ff = "ffmpeg -loglevel error -y -f x11grab -framerate 6 -video_size 1920x1080 -i :91 -t 1500.0 out.ts"
    assert re.search(rb.RECORDER_PATTERN, ff)
    assert not re.search(rb.RECORDER_PATTERN, "timeout -k 5 1510 " + ff)
    assert rb.stop_recorder_cmd("/srv/c9") == ["sudo", "pkill", "-INT", "-f", rb.RECORDER_PATTERN]
    assert rb.stop_recorder_cmd(None)[0] == "pkill"


def test_build_spans_cut_the_build_at_stage_changes():
    labs = [(0, 1.0, "a", {"tool": "x"}), (1, 2.0, None, {"tool": "x"}), (2, 3.0, "b", {"tool": "x"}),
            (3, 4.0, "b", {"tool": "x"}), (4, 5.0, "a", {"tool": "x"}), (5, 99.0, "z", {"tool": "x"})]
    assert BV.build_spans(labs, 0.5, 6.0) == [(0.5, 1.0, None), (1.0, 3.0, "a"), (3.0, 5.0, "b"), (5.0, 6.0, "a")]


def test_warp_gives_every_short_stage_time_and_keeps_the_length():
    seg = (0.0, 60.0, 22.0)
    spans = [(0.0, 4.0, "setup"), (4.0, 5.0, "bass"), (5.0, 6.0, "pad"), (6.0, 60.0, "mix")]
    pcs = BV.warp_segment(seg, spans)
    assert [(a, b) for a, b, _ in pcs] == [(a, b) for a, b, _ in spans]
    assert sum(n for *_, n in pcs) == pytest.approx(22.0)
    outs = [n for *_, n in pcs]
    assert min(outs[1:3]) >= 1.4 - 1 / 24 and outs[3] > 10
    assert all(abs(n * 24 - round(n * 24)) < 1e-9 for n in outs)          # whole frames
    # never slower than min_speed: a 0.5 s stage gets 0.5 / 0.7 s
    pcs = BV.warp_segment((0.0, 30.0, 10.0), [(0.0, 0.5, "a"), (0.5, 30.0, "b")])
    assert pcs[0][2] == pytest.approx(0.5 / 0.7, abs=1 / 24)
    assert BV.warp_segment((0.0, 10.0, 5.0), [])[0][2] == pytest.approx(5.0)


def test_live_deep_build_keeps_bass_pad_and_hook_captions():
    """2026-11-11: the first live run's deep build wrote the bass, pad and
    hook in ~1 s each; at one speed their captions folded into the drums'."""
    tr = _deep_trace(mix_secs=50.0)
    m = BV.trace_marks(tr)
    caps = BV.captions_for(tr)
    segs = BV.cut_segments(m)
    one_speed = [t for *_, t in BV.caption_timeline(BV.stage_labels(tr, caps), segs, 4.0)]
    plan = BV.cut_plan(tr, "rec.mp4", "play.mp4", 0.6, m["start"], "/w", caps=caps)
    warped = [t for *_, t in BV.caption_timeline(BV.stage_labels(tr, caps), plan["pieces"], 4.0)]
    assert caps["bass"] not in one_speed and caps["chords"] not in one_speed
    for k in ("drums", "bass", "chords", "hook"):
        assert caps[k] in warped
    assert sum(n for *_, n in plan["pieces"]) == pytest.approx(sum(n for *_, n in segs))
    assert plan["end"] == pytest.approx(4.0 + 34.0 + 12.0)
    assert len(plan["commands"]) == len(plan["pieces"]) + 2
    ass = BV.captions_ass(tr, plan["pieces"], 4.0, 12.0, "the drop", "x.mp3", caps=caps, groups=plan["segments"])
    assert ass.count(",Status,") == 4                                 # build, mix, finish, the file name


def test_camera_refits_after_a_track_is_added():
    rb = _rb()
    acts = []
    cam = rb.Camera(lambda *n: acts.append(n), lambda *a, **k: None)
    for i, tool in enumerate(["create_midi_track", "create_midi_track", "create_midi_track", "insert_midi_notes",
                              "insert_midi_notes"]):
        cam.before(tool, 100.0 + i * 0.5)          # all inside the 4 s window
    fits = [a for a in acts if ("Editor", "fit_all_tracks") in a]
    # the first call (view change), then after each new track; not after plain notes
    assert len(fits) == 4
