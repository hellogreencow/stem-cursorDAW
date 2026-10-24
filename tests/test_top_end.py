"""Top-end hints in the style guide (2026-10-24)."""
from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.tools import registry
from stem.tools.mixing import AIR_DB, AIR_HZ, MasterChain


def test_dark_styles_carry_the_top_end_hint():
    ctx = ToolContext(bridge=MockBridge())
    for style in ("diplo", "french house"):
        g = registry.execute("get_style_guide", {"style": style}, ctx)
        assert "air shelf" in g["mix"]["top_end"] and "2-5 kHz" in g["mix"]["top_end"]


def test_master_chain_air_defaults_are_the_measured_ones():
    m = MasterChain()
    assert (m.air_db, m.air_hz) == (AIR_DB, AIR_HZ) == (4.0, 6000.0)
    assert MasterChain(air_db=0).air_db == 0
