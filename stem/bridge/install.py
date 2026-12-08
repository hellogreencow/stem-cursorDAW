"""Put Stem's bridge where Ardour runs it.

Two files make the live bridge (README, "Connecting to real Ardour"):

* ``stem_bridge.lua``, a small loader Ardour runs as an Action Hook. It
  lives in Ardour's own scripts folder.
* ``bridge_impl.lua``, the whole API, which the loader compiles from
  ``~/.stem/bridge_impl.lua`` and re-reads when ``~/.stem/reload`` appears.

Until 2026-10-26 only the web UI (``--ui``) copied ``bridge_impl.lua`` into
``~/.stem``. ``python -m stem.cli``, the agent daemon and the example scripts
did not, so on a fresh machine the loader found nothing to run, the CLI fell
back to the mock session, and an older copy left in ``~/.stem`` kept running
whatever version it was. Every live entry point now calls
:func:`install_bridge_impl` first, and ``python -m stem.bridge.install`` does
both files in one step. ``STEM_NO_BRIDGE_INSTALL=1`` turns the copy off for
a harness that keeps its own wrapper there.
"""
import os
import shutil
import sys
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parent
IMPL_SRC = BRIDGE_DIR / "bridge_impl.lua"
LOADER_SRC = BRIDGE_DIR / "stem_bridge.lua"
SUPPORTED_MAJORS = (8, 9)


def _home(home=None) -> Path:
    return Path(home) if home is not None else Path.home()


def install_bridge_impl(home=None) -> dict:
    """Copy bridge_impl.lua into ~/.stem when it is missing or different.

    A changed copy also drops ``~/.stem/reload`` so a loader already running
    inside Ardour picks the new version up on its next tick instead of after
    its 10 s safety-net reload. Returns what happened, for the caller to say.
    """
    stem_dir = _home(home) / ".stem"
    if os.environ.get("STEM_NO_BRIDGE_INSTALL") == "1":
        # a harness that keeps its own wrapper at ~/.stem/bridge_impl.lua
        # (LIVE_ARDOUR.md) opts out
        return {"path": str(stem_dir / "bridge_impl.lua"), "changed": False,
                "skipped": "STEM_NO_BRIDGE_INSTALL=1"}
    stem_dir.mkdir(parents=True, exist_ok=True)
    dst = stem_dir / "bridge_impl.lua"
    body = IMPL_SRC.read_text()
    if dst.exists() and dst.read_text() == body:
        return {"path": str(dst), "changed": False}
    existed = dst.exists()
    tmp = dst.with_name(dst.name + ".tmp")
    tmp.write_text(body)
    os.replace(tmp, dst)          # the loader never reads half a file
    (stem_dir / "reload").write_text("1\n")
    return {"path": str(dst), "changed": True, "replaced_older": existed}


def ardour_script_dirs(home=None, platform=None, majors=SUPPORTED_MAJORS,
                       create_for=None) -> list:
    """Ardour's per-user scripts folders for 8.x and 9.x on this machine.

    Only versions whose config folder already exists are returned (Ardour
    makes it on first run), plus ``create_for`` (a major version) when asked.
    """
    home = _home(home)
    platform = platform or sys.platform
    out = []
    for major in majors:
        if platform == "darwin":
            cfg = home / "Library" / "Preferences" / f"Ardour{major}"
        else:
            base = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
            if home != Path.home():
                base = home / ".config"
            cfg = base / f"ardour{major}"
        if cfg.is_dir() or create_for == major:
            out.append(cfg / "scripts")
    return out


def install_loader(home=None, platform=None, create_for=None) -> list:
    """Copy stem_bridge.lua into each Ardour scripts folder found."""
    done = []
    for scripts in ardour_script_dirs(home, platform, create_for=create_for):
        scripts.mkdir(parents=True, exist_ok=True)
        dst = scripts / LOADER_SRC.name
        shutil.copyfile(LOADER_SRC, dst)
        done.append(str(dst))
    return done


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    create_for = None
    if "--ardour" in argv:
        i = argv.index("--ardour")
        try:
            create_for = int(argv[i + 1])
        except (IndexError, ValueError):
            print("usage: python -m stem.bridge.install [--ardour 8|9]")
            return 2
    impl = install_bridge_impl()
    print(("installed " if impl["changed"] else "up to date: ") + impl["path"])
    loaders = install_loader(create_for=create_for)
    for p in loaders:
        print("installed " + p)
    if not loaders:
        print("No Ardour 8 or 9 settings folder found. Start Ardour once, or "
              "run again with --ardour 9 (or 8) to create it.")
        return 1
    print("In Ardour: Edit > Lua Scripts > Script Manager > Action Hooks > "
          "Add, pick \"Stem Agent Bridge\" (once; Ardour remembers it). "
          "Then run: python -m stem.cli --ardour")
    return 0


if __name__ == "__main__":
    sys.exit(main())
