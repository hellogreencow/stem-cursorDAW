"""The moombahton guide's opt-in chop shelf (measured 2026-10-31, LIVE_ARDOUR.md
"Chop and stab top end"): present, names the measured setting, and stays opt-in."""
from stem import styles


def test_moombahton_guide_carries_the_measured_chop_shelf():
    hint = styles.STYLES["moombahton"]["mix"]["chop_top"]
    assert "ACE EQ" in hint and "Frequency H 7000" in hint and "Gain H 8" in hint
    assert hint.startswith("optional")
    assert "2-5 kHz" in hint


def test_chop_shelf_is_not_a_default_elsewhere():
    for name, s in styles.STYLES.items():
        if name != "moombahton":
            assert "chop_top" not in s["mix"]


def test_style_guide_tool_returns_the_chop_hint():
    from stem.tools import registry
    from stem.agent.loop import ToolContext
    from stem.bridge.mock import MockBridge
    r = registry.execute("get_style_guide", {"style": "diplo"}, ToolContext(bridge=MockBridge()))
    assert "Frequency H 7000" in r["mix"]["chop_top"]
