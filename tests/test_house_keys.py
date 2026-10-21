"""House keys: Stem brightens the MDA ePiano it picks (2026-10-21).

MDA ePiano "Default" had almost nothing above 2 kHz. Measured on 9.8 from an
exported Am9 stab: Treble Boost 1.0 + Hardness 0.75 lift 2-5 kHz by 5.3 dB
at the same pitch. The style guide hands those settings with the pick.
"""
from stem import sounds
from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.tools import registry


def test_the_epiano_pick_carries_the_brighter_settings(monkeypatch):
    ctx = ToolContext(bridge=MockBridge())
    installed = [{"id": sounds.EPIANO, "name": "MDA ePiano", "presets": ["Default"]}]
    monkeypatch.setattr(ctx.bridge, "list_instruments", lambda: installed, raising=False)
    g = registry.execute("get_style_guide", {"style": "deep house"}, ctx)
    keys = g["instruments"].get("keys")
    assert keys and keys["instrument_id"] == sounds.EPIANO, g
    assert keys["set_parameters"] == {"Treble Boost": 1.0, "Hardness": 0.75}
    assert "Treble Boost 1.0" in keys["why"]


def test_settings_only_for_the_preset_they_were_measured_on():
    assert set(sounds.PRESET_SETUPS) == {(sounds.EPIANO, "Default")}
