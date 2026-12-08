"""Hydrogen kits outside the standard folders (2026-10-29).

Re-rendering the deep house replay in a fresh Ardour 9.8 chroot, the kits
lived at /srv/c9/usr/share/hydrogen/data/drumkits and ``python -m stem.kits
install`` only looked in the four standard places, so it said
"hydrogen-drumkits not found" and the replay then died on a KeyError for the
missing drum kit. ``--hydrogen-dir`` and ``STEM_HYDROGEN_DIRS`` now point it
at any folder.
"""
from stem import kits

from .test_deep_house import _fake_hydrogen


def test_hydrogen_dirs_take_extra_and_env_folders_first(tmp_path, monkeypatch):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(); b.mkdir()
    monkeypatch.setenv("STEM_HYDROGEN_DIRS", f"{b}:{tmp_path / 'missing'}")
    monkeypatch.setattr(kits, "HYDROGEN_DIRS", ())
    assert kits.hydrogen_dirs([str(a), str(a)]) == [str(a), str(b)]


def test_hydrogen_dirs_without_env_are_the_standard_ones(monkeypatch, tmp_path):
    monkeypatch.delenv("STEM_HYDROGEN_DIRS", raising=False)
    monkeypatch.setattr(kits, "HYDROGEN_DIRS", (str(tmp_path), str(tmp_path / "nope")))
    assert kits.hydrogen_dirs() == [str(tmp_path)]


def test_cli_install_reads_kits_from_hydrogen_dir(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("STEM_HYDROGEN_DIRS", raising=False)
    monkeypatch.setattr(kits, "HYDROGEN_DIRS", ())
    root = _fake_hydrogen(tmp_path / "h")[0]
    rc = kits.main(["install", "--dest", str(tmp_path / "lv2"), "--hydrogen-dir", root])
    out = capsys.readouterr().out
    assert rc == 0 and "installed Stem Deep House Kit" in out
    assert (tmp_path / "lv2" / kits.BUNDLE / "manifest.ttl").exists()


def test_cli_install_without_kits_names_the_flag(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("STEM_HYDROGEN_DIRS", raising=False)
    monkeypatch.setattr(kits, "HYDROGEN_DIRS", ())
    rc = kits.main(["install", "--dest", str(tmp_path / "lv2"),
                    "--hydrogen-dir", str(tmp_path / "nowhere")])
    out = capsys.readouterr().out
    assert rc == 1
    assert "not a folder" in out and "--hydrogen-dir" in out
    assert not (tmp_path / "lv2").exists()
