# SPDX-License-Identifier: AGPL-3.0-or-later
"""Builds the packages of Pyrsos for Debian, Ubuntu and Raspberry Pi OS (decision 0166).

    uv run python -m tools.installer.deb [--to dist] [--keep FOLDER] [--release TAG]

One ``pyrsos_VERSION_ARCHITECTURE.deb`` for amd64 and one for arm64, on any Linux with ``uv``,
git and ``dpkg-deb``. Each holds a Python for Linux, the packages of ``uv.lock`` for a station
and Pyrsos, in /opt/pyrsos. Hamlib comes from the distribution. What is fetched is named in
``build.py`` with its SHA-256. ``linux/`` has the files that go in as they are."""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from tools.installer.build import (
    HERE,
    ROOT,
    commit,
    compiled,
    packages,
    python_folder,
    run,
    version_of,
)

LINUX = HERE / "linux"
ARCHITECTURES = {  # Debian's name, and that of the wheels and of the modem's library
    "amd64": "x86_64",
    "arm64": "aarch64",
}
LIB = "lib/python3.12"
# Python's own parts that no station uses, as in the installer for Windows. Its program has the
# whole library in it. The module for Berkeley DB is under a licence of its own.
LEFT_OUT = (
    *("include", "share", "lib/pkgconfig", "lib/libpython3*"),
    *("lib/libtcl*", "lib/tcl*", "lib/tk*", "lib/itcl*", "lib/thread*"),
    *("bin/*config", "bin/2to3*", "bin/idle*", "bin/pip*", "bin/pydoc*"),
    *(f"{LIB}/site-packages", f"{LIB}/config-*"),
    *(f"{LIB}/ensurepip", f"{LIB}/idlelib", f"{LIB}/lib2to3", f"{LIB}/pydoc_data"),
    *(f"{LIB}/tkinter", f"{LIB}/turtledemo", f"{LIB}/turtle.py", f"{LIB}/venv"),
    *(f"{LIB}/lib-dynload/_dbm.*", f"{LIB}/lib-dynload/_tkinter.*"),
)
PLACES = {  # where a file of linux/ goes, and its mode
    "pyrsos": ("usr/bin", 0o755),
    "pyrsos.desktop": ("usr/share/applications", 0o644),
    "pyrsos-demo.desktop": ("usr/share/applications", 0o644),
    "pyrsos-report.desktop": ("usr/share/applications", 0o644),
    "70-pyrsos.rules": ("usr/lib/udev/rules.d", 0o644),
    "copyright": ("usr/share/doc/pyrsos", 0o644),
    "preinst": ("DEBIAN", 0o755),
    "postinst": ("DEBIAN", 0o755),
    "prerm": ("DEBIAN", 0o755),
}


def debian_version(version: str, release: str | None) -> str:
    """Between releases, later than the release before and than each commit before."""
    if release:
        return version
    when = run("git", "log", "-1", "--format=%cd", "--date=format-local:%Y%m%d%H%M%S", TZ="UTC")
    return f"{version}+{when.strip()}.{commit().replace(' ', '.')}"


def put(source: Path, folder: Path, mode: int = 0o644) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copy(source, folder)
    (folder / source.name).chmod(mode)


def build(to: Path, parts: Path, architecture: str, version: str) -> Path:
    machine = ARCHITECTURES[architecture]
    out = to.resolve() / f"pyrsos_{version}_{architecture}.deb"
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        root = work / "root"
        place = root / "opt/pyrsos"
        python = python_folder(parts, place, f"python-linux-{architecture}.tar.gz", LEFT_OUT)
        library = f"pyrsos-modem-linux-{machine}.so"
        packages(python / LIB / "site-packages", work, f"{machine}-manylinux_2_28", library)
        compiled(python, LIB, "/opt/pyrsos")
        (place / "pyrsos-commit.txt").write_text(commit() + "\n", "ascii")
        put(ROOT / "LICENSE", place)
        put(HERE / "pyrsos.svg", root / "usr/share/icons/hicolor/scalable/apps")
        for name, (folder, mode) in PLACES.items():
            put(LINUX / name, root / folder, mode)
        size = sum(p.lstat().st_size for p in root.rglob("*") if p.is_file()) // 1024
        control = (LINUX / "control").read_text("utf-8")
        for key, value in (("VERSION", version), ("ARCHITECTURE", architecture), ("SIZE", size)):
            control = control.replace(f"@{key}@", str(value))
        (root / "DEBIAN/control").write_text(control, "utf-8")
        for path in (root, *root.rglob("*")):  # whatever the umask of who builds it
            if not path.is_symlink():
                path.chmod(0o755 if path.is_dir() or path.stat().st_mode & 0o100 else 0o644)
        run("dpkg-deb", "--root-owner-group", "-Zxz", "--build", root, out)
    return out


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m tools.installer.deb")
    p.add_argument("--to", type=Path, default=ROOT / "dist", help="where the packages go")
    p.add_argument("--keep", type=Path, help="a folder that keeps what is fetched")
    p.add_argument("--release", metavar="TAG", help="the tag of the release they are for")
    args = p.parse_args(argv)
    version = debian_version(version_of(args.release), args.release)
    args.to.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        parts = args.keep.resolve() if args.keep else Path(temporary)
        parts.mkdir(parents=True, exist_ok=True)
        for architecture in ARCHITECTURES:
            out = build(args.to, parts, architecture, version)
            print(f"{out}: {out.stat().st_size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
