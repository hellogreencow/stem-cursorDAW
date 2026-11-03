"""First-run paths a new user takes from the README (2026-10-26).

* Every live entry point installs ~/.stem/bridge_impl.lua (before, only the
  web UI did, so `python -m stem.cli` on a fresh machine had a loader inside
  Ardour with nothing to run and fell back to the mock session).
* `python -m stem.bridge.install` puts the loader in Ardour's scripts folder.
* "set the tempo to 90" (the README's example) sets 90, not 120.
"""
import os
from pathlib import Path

import pytest

from stem.bridge import install
from stem.agent.loop import ToolContext
from stem.agent.local_fallback import handle_local_intent, _tempo
from stem.bridge.mock import MockBridge

ROOT = Path(__file__).resolve().parents[1]


def test_install_copies_impl_and_drops_reload(tmp_path, monkeypatch):
    monkeypatch.delenv("STEM_NO_BRIDGE_INSTALL", raising=False)
    r = install.install_bridge_impl(home=tmp_path)
    dst = tmp_path / ".stem" / "bridge_impl.lua"
    assert r["changed"] and dst.read_text() == install.IMPL_SRC.read_text()
    assert (tmp_path / ".stem" / "reload").exists()
    (tmp_path / ".stem" / "reload").unlink()
    # same version: nothing written, no reload asked
    assert install.install_bridge_impl(home=tmp_path)["changed"] is False
    assert not (tmp_path / ".stem" / "reload").exists()


def test_install_replaces_an_older_copy(tmp_path, monkeypatch):
    monkeypatch.delenv("STEM_NO_BRIDGE_INSTALL", raising=False)
    d = tmp_path / ".stem"
    d.mkdir()
    (d / "bridge_impl.lua").write_text("return function() end -- old\n")
    r = install.install_bridge_impl(home=tmp_path)
    assert r["changed"] and r["replaced_older"]
    assert (d / "bridge_impl.lua").read_text() == install.IMPL_SRC.read_text()
    assert not (d / "bridge_impl.lua.tmp").exists()


def test_install_opt_out_for_harness_wrappers(tmp_path, monkeypatch):
    monkeypatch.setenv("STEM_NO_BRIDGE_INSTALL", "1")
    d = tmp_path / ".stem"
    d.mkdir()
    (d / "bridge_impl.lua").write_text("-- harness wrapper\n")
    assert install.install_bridge_impl(home=tmp_path)["skipped"]
    assert (d / "bridge_impl.lua").read_text() == "-- harness wrapper\n"


def test_loader_goes_to_existing_ardour_config_dirs(tmp_path):
    (tmp_path / ".config" / "ardour9").mkdir(parents=True)
    done = install.install_loader(home=tmp_path, platform="linux")
    assert done == [str(tmp_path / ".config/ardour9/scripts/stem_bridge.lua")]
    assert Path(done[0]).read_text() == install.LOADER_SRC.read_text()
    # nothing for 8 unless asked
    done = install.install_loader(home=tmp_path, platform="linux", create_for=8)
    assert str(tmp_path / ".config/ardour8/scripts/stem_bridge.lua") in done


def test_loader_mac_path(tmp_path):
    (tmp_path / "Library/Preferences/Ardour8").mkdir(parents=True)
    done = install.install_loader(home=tmp_path, platform="darwin")
    assert done == [str(tmp_path / "Library/Preferences/Ardour8/scripts/stem_bridge.lua")]


def test_loader_reads_the_path_install_writes():
    loader = install.LOADER_SRC.read_text()
    assert '"/.stem/bridge_impl.lua"' in loader and '"/.stem/reload"' in loader


@pytest.mark.parametrize("path", [
    "stem/cli.py", "stem/agent_daemon.py", "stem/webserver.py",
    "examples/deep_house_track.py", "examples/diplo_vibe_track.py",
    "examples/afro_house_track.py"])
def test_every_live_entry_point_installs_the_impl(path):
    src = (ROOT / path).read_text()
    assert "install_bridge_impl()" in src, path


def test_cli_installs_before_probing_ardour_but_not_for_mock(monkeypatch):
    from stem import cli
    calls = []
    monkeypatch.setattr(cli, "install_bridge_impl", lambda: calls.append(1))

    class Dead:
        def connected(self):
            return False
    monkeypatch.setattr(cli, "ArdourBridge", Dead)
    cli.pick_bridge(["--mock"])
    assert calls == []
    cli.pick_bridge([])
    assert calls == [1]


@pytest.mark.parametrize("text,bpm", [
    ("set the tempo to 90", 90), ("tempo 128", 128), ("change tempo to 75 bpm", 75),
    ("tempo: 140", 140), ("make it 100 bpm", 100), ("tempo is 95", 95)])
def test_tempo_words(text, bpm):
    assert _tempo(text, default=120.0) == bpm


def test_readme_example_sets_ninety():
    ctx = ToolContext(bridge=MockBridge())
    reply = handle_local_intent("set the tempo to 90", ctx)
    assert "90" in reply
    assert ctx.bridge.get_session_overview().tempo == 90
