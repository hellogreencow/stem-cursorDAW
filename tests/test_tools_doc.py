"""TOOLS.md lists every tool the agent can call (2026-10-26).

Before this the README described the tools in prose and 37 of the 68
registered tools (31 of them new on this branch) were named nowhere in the
docs. TOOLS.md is generated from the registry; regenerate it with
`python scripts/gen_tools_md.py` when a tool is added or its description
changes.
"""
import importlib.util
from pathlib import Path

from stem.tools import registry
from stem.tools import generation_tools  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]


def _gen():
    spec = importlib.util.spec_from_file_location(
        "gen_tools_md", ROOT / "scripts" / "gen_tools_md.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_every_registered_tool_is_in_tools_md():
    doc = (ROOT / "TOOLS.md").read_text()
    missing = [n for n in registry._tools if f"`{n}`" not in doc]
    assert not missing, f"not in TOOLS.md (run scripts/gen_tools_md.py): {missing}"


def test_tools_md_is_current():
    assert (ROOT / "TOOLS.md").read_text() == _gen().render(), (
        "TOOLS.md is stale: run python scripts/gen_tools_md.py")


def test_readme_points_at_tools_md():
    assert "TOOLS.md" in (ROOT / "README.md").read_text()


def test_first_sentence_keeps_abbreviations_whole():
    fs = _gen().first_sentence
    assert fs("Copy it, e.g. a loop. More here.") == "Copy it, e.g. a loop."
    assert fs("Pan (-1 left .. 1 right) here. Next.") == "Pan (-1 left .. 1 right) here."
