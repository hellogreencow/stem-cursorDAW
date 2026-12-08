"""Drum kits and what really plays the gm: instruments (2026-10-10).

Live on stock Debian Ardour 8.12 and 9.8 (LIVE_ARDOUR.md, 2026-10-10): the
only instruments installed are ACE Reasonable Synth and ACE Fluid Synth
(silent until a SoundFont is loaded). list_instruments still offered 129
"General MIDI" instruments and a "General MIDI Drum Kit", because it looked
for a-fluidsynth, while create_midi_track plays gm: ids with GMSynth and,
without it, falls back to Reasonable Synth. So "make me a beat" gave a drum
track that played pitched tones, the tool answered with the requested
instrument id, and the bridge's own warning never reached the agent.

Now:
- gm:drums loads a sampled drum kit (AVL Drumkits) when one is installed,
  which plays GM drum notes on any channel; else GMSynth (drums only on
  channel 10); else the fallback, with a note saying the drums will sound as
  tones and how to get a kit.
- list_instruments offers gm: ids only when something will play them, and
  flags drum kits.
- create_midi_track reports what was actually loaded, and its note.
"""
import pytest

from stem.bridge.ardour import ArdourBridge
from stem.tools import core

from .luaharness import call, requires_lua, run_script

GMSYNTH = "http://gareus.org/oss/lv2/gmsynth"
REASONABLE = "https://community.ardour.org/node/7596"
FLUID = "urn:ardour:a-fluidsynth"
AVL = "http://gareus.org/oss/lv2/avldrums#BlackPearl"
AVL_MULTI = "http://gareus.org/oss/lv2/avldrums#BlackPearlMulti"
DEBIAN_STOCK = [REASONABLE, FLUID]


def route(step, name):
    # the mock session already holds "Chords" and "Drums"; tests make "Beat"
    return next(r for r in step.state["routes"] if r["name"] == name)


def create(name, instrument_id=None):
    args = {"name": name}
    if instrument_id:
        args["instrument_id"] = instrument_id
    return call("create_midi_track", args)


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_drums_load_a_drum_kit_when_one_is_installed(tmp_path, ardour):
    steps, _ = run_script(tmp_path, [create("Beat", "gm:drums")],
                          ardour=ardour, plugins=DEBIAN_STOCK + [GMSYNTH, AVL_MULTI, AVL])
    r = steps[-1].result
    assert r["instrument_id"] == AVL            # the stereo kit, not the multi-out one
    assert r["drum_kit"] is True
    assert r["drum_channel"] == "any"
    assert "note" not in r
    assert route(steps[-1], "Beat")["instrument"] == AVL


@requires_lua
def test_drums_fall_back_to_gmsynth_and_say_which_channel(tmp_path):
    steps, _ = run_script(tmp_path, [create("Beat", "gm:drums")],
                          plugins=DEBIAN_STOCK + [GMSYNTH])
    r = steps[-1].result
    assert r["instrument_id"] == GMSYNTH
    assert r["drum_channel"] == 9
    assert "channel 10" in r["note"] and "channel 9" in r["note"]
    assert "drum_kit" not in r


@requires_lua
@pytest.mark.parametrize("ardour", ["8", "9"])
def test_drums_on_stock_debian_say_they_will_play_as_tones(tmp_path, ardour):
    steps, _ = run_script(tmp_path, [create("Beat", "gm:drums")],
                          ardour=ardour, plugins=DEBIAN_STOCK)
    r = steps[-1].result
    assert r["instrument_id"] == REASONABLE     # never the silent fluid synth
    assert r["requested_id"] == "gm:drums"
    assert "pitched tones" in r["note"] and "avldrums.lv2" in r["note"]
    assert "drum_kit" not in r and "drum_channel" not in r


@requires_lua
def test_no_instrument_at_all_says_the_track_is_silent(tmp_path):
    steps, _ = run_script(tmp_path, [create("Beat", "gm:drums")])
    r = steps[-1].result
    assert not r.get("instrument")              # the bridge's JSON leaves false out
    assert "silent" in r["note"]


@requires_lua
def test_a_gm_program_never_lands_on_a_drum_kit(tmp_path):
    steps, calls = run_script(tmp_path, [create("Bass", "gm:33")],
                              plugins=DEBIAN_STOCK + [AVL])
    r = steps[-1].result
    assert r["instrument_id"] == REASONABLE
    assert "No General MIDI synth" in r["note"]
    steps, calls = run_script(tmp_path / "gm", [create("Bass", "gm:33")],
                              plugins=DEBIAN_STOCK + [AVL, GMSYNTH])
    r = steps[-1].result
    assert r["instrument_id"] == GMSYNTH and r["gm_program"] == 33
    assert "program 33" in calls


@requires_lua
def test_asking_for_a_kit_by_id_flags_it_as_a_drum_kit(tmp_path):
    steps, _ = run_script(tmp_path, [create("Kit", AVL)], plugins=DEBIAN_STOCK + [AVL])
    r = steps[-1].result
    assert r["instrument_id"] == AVL and r["drum_kit"] is True and r["drum_channel"] == "any"


@requires_lua
def test_list_instruments_says_what_plays_gm_ids_and_flags_kits(tmp_path):
    steps, _ = run_script(tmp_path, [call("list_instruments")], plugins=DEBIAN_STOCK)
    r = steps[-1].result
    assert r["general_midi"] in ({}, [])        # an empty Lua table encodes as []
    fluid = next(i for i in r["instruments"] if i["id"] == FLUID)
    assert "silent" in fluid["note"]

    steps, _ = run_script(tmp_path / "kit", [call("list_instruments")],
                          plugins=DEBIAN_STOCK + [AVL])
    r = steps[-1].result
    assert r["general_midi"]["drums"]["id"] == AVL
    assert r["general_midi"]["drums"]["any_channel"] is True
    assert r["general_midi"].get("programs") is None
    assert next(i for i in r["instruments"] if i["id"] == AVL)["drum_kit"] is True

    steps, _ = run_script(tmp_path / "gm", [call("list_instruments")],
                          plugins=DEBIAN_STOCK + [GMSYNTH])
    gm = steps[-1].result["general_midi"]
    assert gm["programs"]["id"] == GMSYNTH
    assert gm["drums"] == {"id": GMSYNTH, "name": "General MIDI Synth",
                           "any_channel": False, "channel": 9}


# ---- Python side ----

class FakeBridge(ArdourBridge):
    def __init__(self, answers):
        self.rpc_timeout = 1.0
        self._action_seq = []
        self.answers = answers

    def _call(self, method, args=None):
        return self.answers[method]


def entries(answer):
    return [{"id": u, "name": u, "creator": "", "category": "", "type": "LV2",
             "presets": []} for u in answer]


def ids(instruments):
    return {i["id"] for i in instruments}


def test_stock_debian_offers_no_gm_instruments():
    # nothing plays gm: ids; the Lua side's empty table arrives as []
    b = FakeBridge({"list_instruments": {"instruments": entries(DEBIAN_STOCK),
                                         "general_midi": []}})
    got = b.list_instruments()
    assert not any(i.startswith("gm:") for i in ids(got))


def test_an_old_bridge_with_only_fluid_synth_offers_no_gm_instruments():
    # the bug: a-fluidsynth alone used to unlock 129 gm: ids and a drum kit
    b = FakeBridge({"list_instruments": {"instruments": entries(DEBIAN_STOCK)}})
    assert not any(i.startswith("gm:") for i in ids(b.list_instruments()))


def test_an_old_bridge_with_gmsynth_offers_gm_ids_and_drums_on_channel_9():
    b = FakeBridge({"list_instruments": {"instruments": entries(DEBIAN_STOCK + [GMSYNTH])}})
    got = b.list_instruments()
    assert {"gm:0", "gm:33", "gm:127", "gm:drums"} <= ids(got)
    drums = next(i for i in got if i["id"] == "gm:drums")
    assert drums["drum_kit"] is True and "channel 9" in drums["note"]


def test_a_drum_kit_alone_offers_gm_drums_without_a_channel_rule():
    b = FakeBridge({"list_instruments": {
        "instruments": entries(DEBIAN_STOCK + [AVL]),
        "general_midi": {"drums": {"id": AVL, "name": "Black Pearl Drumkit",
                                   "any_channel": True}}}})
    got = b.list_instruments()
    assert "gm:33" not in ids(got)
    drums = next(i for i in got if i["id"] == "gm:drums")
    assert drums["drum_kit"] is True and "note" not in drums
    assert "Black Pearl" in drums["creator"]


class Ctx:
    def __init__(self, bridge):
        self.bridge = bridge


def test_create_midi_track_tool_reports_what_was_loaded_and_the_note():
    note = "No drum instrument is installed ... pitched tones ..."
    b = FakeBridge({"create_midi_track": {
        "track_id": "Drums", "action_id": "j1", "undoable": True, "instrument": True,
        "instrument_id": REASONABLE, "instrument_name": "ACE Reasonable Synth",
        "requested_id": "gm:drums", "preset": "", "note": note}})
    out = core.create_midi_track(core.CreateTrack(name="Drums", instrument_id="gm:drums"),
                                 Ctx(b))
    assert out["track_id"] == "Drums"
    assert out["requested_id"] == "gm:drums"
    assert out["instrument_id"] == REASONABLE
    assert out["instrument_name"] == "ACE Reasonable Synth"
    assert out["note"] == note


def test_create_midi_track_tool_with_the_mock_bridge_is_unchanged():
    from stem.bridge.mock import MockBridge
    out = core.create_midi_track(core.CreateTrack(name="Keys", instrument_id="mock.piano"),
                                 Ctx(MockBridge()))
    assert out["instrument_id"] == "mock.piano" and "note" not in out


@requires_lua
def test_multi_output_kits_are_listed_but_not_offered_as_the_drum_kit(tmp_path):
    steps, _ = run_script(tmp_path, [call("list_instruments")],
                          plugins=DEBIAN_STOCK + [AVL_MULTI])
    r = steps[-1].result
    multi = next(i for i in r["instruments"] if i["id"] == AVL_MULTI)
    assert "drum_kit" not in multi and "stereo version" in multi["note"]
    assert r["general_midi"] in ({}, [])


def test_list_instruments_tool_says_when_there_is_no_drum_kit():
    stock = FakeBridge({"list_instruments": {"instruments": entries(DEBIAN_STOCK),
                                             "general_midi": []}})
    out = core.list_instruments(core.InstrumentSearch(), Ctx(stock))
    assert "avldrums.lv2" in out["note"]
    kit = FakeBridge({"list_instruments": {
        "instruments": entries(DEBIAN_STOCK) + [dict(entries([AVL])[0], drum_kit=True)],
        "general_midi": {"drums": {"id": AVL, "name": "Black Pearl Drumkit",
                                   "any_channel": True}}}})
    out = core.list_instruments(core.InstrumentSearch(), Ctx(kit))
    assert "note" not in out
