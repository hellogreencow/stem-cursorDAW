"""What the agent sees of the session: pan, solo, instruments, meter, markers.

Found live on 2026-10-11 while making a whole beat by chat on stock Ardour
8.12 and 9.8 (drums on an AVL kit, bass and chords on Reasonable Synth,
arranged to 8 bars, exported): every step worked and sounded right, but the
bridge's get_session_overview sent only name, kind, gain and mute. So on
real Ardour get_mixer_state said every track was centred, unsoloed and had
no plugins, the overview said 4/4 and no markers whatever the session held,
and add_marker's change check answered "nothing measurable changed". The
in-memory MockBridge reported all of these, so the mock suite never saw it.

The bridge now reads them (each read guarded, so a missing binding leaves a
field out rather than failing the overview). Checked live on both versions
against user edits made in Ardour: a pan, a solo, a bypassed delay after
the synth, a 3/4 meter, and markers added and undone through Stem.
"""
import pytest

from stem.bridge.ardour import ArdourBridge
from stem.tools import verification
from stem.tools import registry

from .luaharness import call, requires_lua, run_script, user

AVL = "http://gareus.org/oss/lv2/avldrums#BlackPearl"
SYNTH = "https://community.ardour.org/node/7596"


def as_list(x):
    # an empty Lua table arrives as {}
    return [] if x in ({}, None) else x


def track(overview, name):
    return next(t for t in overview["tracks"] if t["name"] == name)


# ---- the Lua side, against the mock ----

@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_fresh_tracks_report_centre_pan_no_solo_and_their_instrument(tmp_path, ardour):
    steps, _ = run_script(tmp_path, [
        call("create_midi_track", {"name": "Kit", "instrument_id": AVL}),
        call("get_session_overview"),
    ], ardour=ardour, plugins=[SYNTH, AVL])
    ov = steps[-1].result
    kit = track(ov, "Kit")
    assert kit["pan"] == 0 and kit["has_panner"] is True
    assert kit["soloed"] is False
    assert kit["instrument"] == "Black Pearl Drumkit"
    assert kit["plugins"] == [{"name": "Black Pearl Drumkit", "id": AVL,
                               "active": True, "instrument": True}]
    # the mock's default tracks carry no instrument
    assert as_list(track(ov, "Chords")["plugins"]) == []
    assert track(ov, "Chords").get("instrument") is None
    assert ov["meter"] == "4/4"
    assert as_list(ov["markers"]) == []


@requires_lua
def test_mixer_moves_made_in_ardour_show_up(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("create_midi_track", {"name": "Bass", "instrument_id": SYNTH}),
        user("set_pan", track="Bass", azimuth=0.25),
        user("set_solo", track="Chords", value=1),
        user("add_effect", track="Bass", name="ACE Delay", uri="urn:ardour:a-delay",
             active=False),
        call("get_session_overview"),
    ], plugins=[SYNTH])
    ov = steps[-1].result
    bass = track(ov, "Bass")
    assert bass["pan"] == -0.5
    assert bass["instrument"] == "ACE Reasonable Synth"
    assert [p["name"] for p in bass["plugins"]] == ["ACE Reasonable Synth", "ACE Delay"]
    assert bass["plugins"][1] == {"name": "ACE Delay", "id": "urn:ardour:a-delay",
                                  "active": False, "instrument": False}
    assert track(ov, "Chords")["soloed"] is True
    assert track(ov, "Drums")["soloed"] is False


@requires_lua
def test_hard_right_is_plus_one(tmp_path):
    steps, _ = run_script(tmp_path, [
        user("set_pan", track="Drums", azimuth=1.0),
        call("get_session_overview"),
    ])
    assert track(steps[-1].result, "Drums")["pan"] == 1


@requires_lua
def test_a_track_without_a_panner_says_so(tmp_path):
    steps, _ = run_script(tmp_path, [
        user("add_audio_track", name="Mono", panner=False),
        call("get_session_overview"),
    ])
    mono = track(steps[-1].result, "Mono")
    assert mono["has_panner"] is False and mono.get("pan") is None
    assert mono["kind"] == "audio"


@requires_lua
def test_the_meter_is_read_from_the_tempo_map(tmp_path):
    steps, _ = run_script(tmp_path, [
        user("set_meter", divisions=3, note_value=4),
        call("get_session_overview"),
        user("set_meter", divisions=6, note_value=8),
        call("get_session_overview"),
    ])
    assert steps[1].result["meter"] == "3/4"
    assert steps[3].result["meter"] == "6/8"


@requires_lua
def test_markers_and_ranges_are_listed_in_time_order_without_session_or_xrun(tmp_path):
    sr = 48000
    steps, _ = run_script(tmp_path, [
        user("add_location", name="session", samples=0, kind="session", end_samples=10 * sr),
        user("add_location", name="Outro", samples=8 * sr),
        user("add_location", name="xrun1", samples=3 * sr, kind="xrun"),
        user("add_location", name="Chorus", samples=2 * sr, kind="range", end_samples=4 * sr),
        call("get_session_overview"),
    ])
    marks = steps[-1].result["markers"]
    assert marks == [
        {"name": "Chorus", "kind": "range", "position": 2, "beat": 4, "end_position": 4},
        {"name": "Outro", "kind": "mark", "position": 8, "beat": 16},
    ]


@requires_lua
def test_a_marker_beat_follows_the_tempo(tmp_path):
    steps, _ = run_script(tmp_path, [
        user("add_location", name="Drop", samples=48000 * 4),
        call("get_session_overview"),
    ], bpm=90)
    assert steps[-1].result["markers"][0]["beat"] == 6


@requires_lua
def test_a_marker_stem_adds_appears_in_the_overview_and_undo_takes_it_out(tmp_path):
    steps, _ = run_script(tmp_path, [
        call("add_marker", {"position_seconds": 2.0, "name": "Verse"}),
        call("get_session_overview"),
        call("undo"),
        call("get_session_overview"),
    ])
    assert [m["name"] for m in steps[1].result["markers"]] == ["Verse"]
    assert as_list(steps[3].result["markers"]) == []


# ---- the Python client ----

class FakeBridge(ArdourBridge):
    def __init__(self, answer):
        self.rpc_timeout = 1.0
        self._action_seq = []
        self.answer = answer

    def _call(self, method, args=None):
        assert method == "get_session_overview"
        return self.answer


LIVE_ANSWER = {
    "name": "beat", "tempo": 90, "meter": "3/4", "sample_rate": 48000,
    "playhead_seconds": 0,
    "tracks": [
        {"track_id": "Drums", "name": "Drums", "kind": "midi", "muted": False,
         "soloed": False, "gain_db": 0, "pan": 0, "has_panner": True,
         "instrument": "Black Pearl Drumkit",
         "plugins": [{"name": "Black Pearl Drumkit", "id": AVL, "active": True,
                      "instrument": True}]},
        {"track_id": "Bass", "name": "Bass", "kind": "midi", "muted": False,
         "soloed": True, "gain_db": -3, "pan": -0.5, "has_panner": True,
         "instrument": "ACE Reasonable Synth",
         "plugins": [{"name": "ACE Reasonable Synth", "id": SYNTH, "active": True,
                      "instrument": True},
                     {"name": "ACE Delay", "id": "urn:ardour:a-delay", "active": False,
                      "instrument": False}]},
        {"track_id": "Mono", "name": "Mono", "kind": "audio", "muted": False,
         "soloed": False, "gain_db": 0, "has_panner": False, "plugins": {}},
    ],
    "markers": [{"name": "Chorus", "kind": "mark", "position": 10.6667, "beat": 16}],
}


class Ctx:
    def __init__(self, bridge):
        self.bridge = bridge


def test_client_carries_pan_solo_plugins_meter_and_markers():
    ov = FakeBridge(LIVE_ANSWER).get_session_overview()
    by = {t.track_id: t for t in ov.tracks}
    assert ov.meter == "3/4"
    assert ov.markers[0]["name"] == "Chorus" and ov.markers[0]["beat"] == 16
    assert by["Bass"].pan == -0.5 and by["Bass"].soloed is True
    assert [p["id"] for p in by["Bass"].plugins] == [SYNTH, "urn:ardour:a-delay"]
    assert by["Mono"].pan is None and by["Mono"].plugins == []


def test_client_keeps_the_old_defaults_for_an_older_bridge():
    old = {"name": "s", "tempo": 120, "sample_rate": 48000, "playhead_seconds": 0,
           "tracks": [{"track_id": "A", "name": "A", "kind": "midi",
                       "muted": False, "gain_db": 0}]}
    ov = FakeBridge(old).get_session_overview()
    assert ov.meter == "4/4" and ov.markers == []
    t = ov.tracks[0]
    assert t.pan == 0.0 and t.soloed is False and t.plugins == []


def test_mixer_and_overview_tools_report_the_instrument_and_real_pan():
    ctx = Ctx(FakeBridge(LIVE_ANSWER))
    mixer = registry.execute("get_mixer_state", {}, ctx)
    strips = {s["track_id"]: s for s in mixer["tracks"]}
    assert strips["Bass"]["pan"] == -0.5 and strips["Bass"]["soloed"] is True
    assert strips["Bass"]["instrument"] == "ACE Reasonable Synth"
    assert strips["Drums"]["instrument"] == "Black Pearl Drumkit"
    assert strips["Mono"]["pan"] is None and strips["Mono"]["instrument"] is None
    assert mixer["meter"] == "3/4"
    ov = registry.execute("get_session_overview", {}, ctx)
    bass = next(t for t in ov["tracks"] if t["track_id"] == "Bass")
    assert bass["instrument"] == "ACE Reasonable Synth"
    assert bass["pan"] == -0.5 and bass["soloed"] is True
    assert ov["markers"][0]["name"] == "Chorus"


def test_a_new_marker_now_counts_as_a_change():
    """Live before the fix: add_marker -> "nothing measurable changed"."""
    before = verification.fingerprint(FakeBridge(dict(LIVE_ANSWER, markers=[])))
    after = verification.fingerprint(FakeBridge(LIVE_ANSWER))
    d = verification.diff(before, after)
    assert d["changed"] and any("markers 0 -> 1" in c for c in d["details"])


def test_a_bypassed_effect_and_a_pan_move_count_as_changes():
    moved = dict(LIVE_ANSWER)
    moved["tracks"] = [dict(t) for t in LIVE_ANSWER["tracks"]]
    moved["tracks"][1]["pan"] = 0.5
    moved["tracks"][1]["plugins"] = LIVE_ANSWER["tracks"][1]["plugins"][:1]
    d = verification.diff(verification.fingerprint(FakeBridge(LIVE_ANSWER)),
                          verification.fingerprint(FakeBridge(moved)))
    assert d["changed"]
    assert "Bass.pan -0.5 -> 0.5" in d["details"]
    assert ("Bass: plugins ACE Reasonable Synth, ACE Delay (bypassed) -> "
            "ACE Reasonable Synth") in d["details"]
