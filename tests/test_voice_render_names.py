"""Voice renders keep the requested track name (2026-11-01).

render_vocal_chop and render_robot_voice write <voice dir>/<name>.wav and
import it; Ardour names the track after the file. They used to pick
"<name> 2.wav" when a file of that name was already in the voice folder
(left by an earlier failed run), so the track came in as "Chop 2". Now the
file is replaced whole. Live on stock Ardour 9.8 (LIVE_ARDOUR.md, "Voice
render names"): a stale Chop.wav was replaced and the track came in as
"Chop"; the import is copied into the session, so the earlier track's audio
is untouched; a second "Chop" in the same session comes in as "Chop.1",
which Stem now says.
"""
import os
import wave

import numpy as np
import pytest

from stem import voice
from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.tools import registry, vocoder


@pytest.fixture
def vdir(tmp_path, monkeypatch):
    d = tmp_path / "voices"
    monkeypatch.setenv("STEM_VOICE_DIR", str(d))
    return d


@pytest.fixture
def ctx(vdir):
    return ToolContext(bridge=MockBridge(tempo=104.0))


NOTES = [{"beat": 8 + i, "beats": 0.75, "pitch": 67 + (i % 3) * 2} for i in range(6)]


def run(c, tool, **kw):
    r = registry.execute(tool, kw, c)
    assert not (isinstance(r, dict) and r.get("error")), r
    return r


def names(c):
    return {t.track_id: t.name for t in c.bridge.get_session_overview().tracks}


def frames(p):
    with wave.open(str(p)) as w:
        return w.getnframes(), w.getnchannels()


def stale(vdir, name, channels):
    vdir.mkdir(parents=True, exist_ok=True)
    a = np.zeros(1000) if channels == 1 else np.zeros((1000, 2))
    (voice.write_wav if channels == 1 else voice.write_wav_stereo)(str(vdir / name), a)


def test_chop_replaces_a_stale_file_and_keeps_the_name(ctx, vdir):
    stale(vdir, "Chop.wav", 2)
    r = run(ctx, "render_vocal_chop", text="oh ay ya", notes=NOTES, name="Chop")
    assert r["file"] == str(vdir / "Chop.wav")
    assert names(ctx)[r["track_id"]] == "Chop"
    assert "name_note" not in r
    n, ch = frames(vdir / "Chop.wav")
    assert ch == 2 and n == pytest.approx(r["seconds"] * voice.SR, abs=0.006 * voice.SR) and n != 1000
    assert sorted(os.listdir(vdir)) == ["Chop.wav"]       # no "Chop 2.wav", no temp file


def test_robot_voice_replaces_a_stale_file_and_keeps_the_name(ctx, vdir):
    stale(vdir, "Robot Voice.wav", 1)
    r = run(ctx, "render_robot_voice", text="feel the mu-sic")
    assert r["file"] == str(vdir / "Robot Voice.wav")
    assert names(ctx)[r["track_id"]] == "Robot Voice"
    assert "name_note" not in r
    assert frames(vdir / "Robot Voice.wav")[0] != 1000
    assert sorted(os.listdir(vdir)) == ["Robot Voice.wav"]


def test_same_render_twice_is_deterministic(ctx, vdir):
    a = run(ctx, "render_vocal_chop", text="oh ay", notes=NOTES, name="Hook")
    first = (vdir / "Hook.wav").read_bytes()
    ctx.bridge.undo(a["action_id"])
    b = run(ctx, "render_vocal_chop", text="oh ay", notes=NOTES, name="Hook")
    assert b["file"] == a["file"] and (vdir / "Hook.wav").read_bytes() == first
    assert names(ctx)[b["track_id"]] == "Hook"


def test_a_name_already_in_the_session_is_reported(ctx, vdir):
    run(ctx, "render_vocal_chop", text="oh", notes=NOTES, name="Chop")
    r = run(ctx, "render_vocal_chop", text="hey", notes=NOTES[:1], name="Chop")
    assert names(ctx)[r["track_id"]] == "Chop.1"
    assert "'Chop'" in r["name_note"] and "'Chop.1'" in r["name_note"]
    assert sorted(os.listdir(vdir)) == ["Chop.wav"]


def test_a_failed_write_keeps_the_old_file_and_leaves_no_temp(ctx, vdir, monkeypatch):
    stale(vdir, "Chop.wav", 2)
    before = (vdir / "Chop.wav").read_bytes()

    def boom(path, audio, sr=voice.SR):
        open(path, "wb").write(b"half")
        raise OSError("disk full")
    monkeypatch.setattr(voice, "write_wav_stereo", boom)
    with pytest.raises(OSError):
        vocoder._write_replacing(voice.write_wav_stereo, str(vdir / "Chop.wav"), None)
    assert (vdir / "Chop.wav").read_bytes() == before
    assert sorted(os.listdir(vdir)) == ["Chop.wav"]
    tracks = len(names(ctx))
    r = registry.execute("render_vocal_chop", {"text": "oh", "notes": NOTES, "name": "Chop"}, ctx)
    assert isinstance(r, dict) and r.get("error")             # the tool reports it
    assert len(names(ctx)) == tracks                         # and imports nothing
    assert sorted(os.listdir(vdir)) == ["Chop.wav"]


def test_mock_import_names_like_ardour(tmp_path):
    b = MockBridge()
    for _ in range(3):
        b.import_audio("", str(tmp_path / "Hey.wav"))
    assert sorted(t.name for t in b.get_session_overview().tracks) == ["Hey", "Hey.1", "Hey.2"]


def test_render_path_slug():
    assert vocoder._render_path("Chop!", "chop")[0] == "Chop"
    assert vocoder._render_path("!!", "chop")[0] == "chop"
    assert vocoder._render_path("Hey 2", "chop")[1].endswith("/Hey 2.wav")
