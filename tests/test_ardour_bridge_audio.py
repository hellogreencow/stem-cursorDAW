import pytest

from stem.bridge.ardour import ArdourBridge


class FakeArdourBridge(ArdourBridge):
    def __init__(self):
        self.rpc_timeout = 1.0
        self._action_seq = []
        self.imported_path = None

    def _call(self, method, args=None):
        if method == "get_session_overview":
            return {"sample_rate": 48000, "tracks": []}
        if method == "import_audio":
            self.imported_path = args["file_path"]
            return {"track_id": "Imported"}
        if method == "get_track_content":
            return {"regions": [{"length_samples": 1000}]}
        raise AssertionError(method)


@pytest.fixture
def source_wav(tmp_path):
    p = tmp_path / "source.wav"
    p.write_bytes(b"RIFF\x00\x00\x00\x00WAVE")
    return str(p)


def test_import_audio_resamples_to_session_rate(monkeypatch, source_wav):
    bridge = FakeArdourBridge()
    monkeypatch.setattr(bridge, "_audio_sample_rate", lambda path: 44100)
    monkeypatch.setattr(bridge, "_resample_audio",
                        lambda path, rate: f"/tmp/resampled-{rate}.wav")

    action_id = bridge.import_audio("", source_wav, 0)

    assert action_id
    assert bridge.imported_path == "/tmp/resampled-48000.wav"


def test_import_audio_keeps_matching_rate(monkeypatch, source_wav):
    bridge = FakeArdourBridge()
    monkeypatch.setattr(bridge, "_audio_sample_rate", lambda path: 48000)
    monkeypatch.setattr(bridge, "_resample_audio",
                        lambda path, rate: (_ for _ in ()).throw(
                            AssertionError("should not resample")))

    bridge.import_audio("", source_wav, 0)

    assert bridge.imported_path == source_wav


def test_import_audio_missing_file_is_an_error_before_ardour_is_asked(tmp_path):
    """Live Ardour (8.12 and 9.8) imported nothing and raised nothing for a
    missing file, and the old path came back as ok/pending."""
    bridge = FakeArdourBridge()
    missing = str(tmp_path / "nope.wav")
    with pytest.raises(FileNotFoundError, match="no such audio file"):
        bridge.import_audio("", missing, 0)
    assert bridge.imported_path is None
    assert bridge._action_seq == []
