# SPDX-License-Identifier: AGPL-3.0-or-later
"""Builds the installer of Pyrsos for Windows (decision 0162).

    uv run python tools/installer/build.py [--to dist] [--keep FOLDER] [--release TAG]

``Pyrsos-Setup-VERSION.exe`` for a release, whose tag has to name that version; without one,
the commit is in the name too, since the version is that of the release before.

On Linux, with ``uv``, git and NSIS (``makensis``). It puts together a folder that runs on its
own: Python for Windows, the packages of ``uv.lock`` for a station, Pyrsos itself and Hamlib.
What it fetches is named below with its SHA-256. ``sources.zip`` beside the installer has the
sources of the programs in it whose licences ask for them to be offered at the same place."""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import urllib.request
import zipfile
from collections.abc import Sequence
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
PYTHON = "3.12"
GITHUB = "https://github.com"
PARTS = {
    "python.tar.gz": (
        f"{GITHUB}/astral-sh/python-build-standalone/releases/download/20260718/"
        "cpython-3.12.13%2B20260718-x86_64-pc-windows-msvc-install_only_stripped.tar.gz",
        "0d422a1439ec308e03f47df551bc30f5994727c456e414b026d202bcda9b7c1c",
    ),
    "python-linux-amd64.tar.gz": (
        f"{GITHUB}/astral-sh/python-build-standalone/releases/download/20260718/"
        "cpython-3.12.13%2B20260718-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz",
        "5854aa6ec71cad00334d5065633c210b2e7feb40956767a59a91791cadcf0b79",
    ),
    "python-linux-arm64.tar.gz": (
        f"{GITHUB}/astral-sh/python-build-standalone/releases/download/20260718/"
        "cpython-3.12.13%2B20260718-aarch64-unknown-linux-gnu-install_only_stripped.tar.gz",
        "f226576b91491ffa5739aa85726521e9031f4d87f80627d64ed348ac77cb31e9",
    ),
    "python-macos-arm64.tar.gz": (
        f"{GITHUB}/astral-sh/python-build-standalone/releases/download/20260718/"
        "cpython-3.12.13%2B20260718-aarch64-apple-darwin-install_only_stripped.tar.gz",
        "9a1e9e06175c10efd8378b904b07fa21bd791ab3345d7cdffeb4a76c9ff55903",
    ),
    "python-license.rst": (
        "https://raw.githubusercontent.com/python/cpython/v3.12.13/Doc/license.rst",
        "341832873fd316a37927e79385093fbbfd40a467428480835fe435a80cadf4e5",
    ),
    "hamlib.zip": (
        f"{GITHUB}/Hamlib/Hamlib/releases/download/4.7.1/hamlib-w64-4.7.1.zip",
        "5b2a5d6efc37171c24ee6ac44e6304710219859f30fa4dfc77688f71b3440402",
    ),
    "hamlib-4.7.1.tar.gz": (
        f"{GITHUB}/Hamlib/Hamlib/releases/download/4.7.1/hamlib-4.7.1.tar.gz",
        "d197a08a3d5d936d7571ae573f745bbba619e88998742c8267e3fcb0fb3d5974",
    ),
    "libusb-1.0.24.tar.bz2": (
        f"{GITHUB}/libusb/libusb/releases/download/v1.0.24/libusb-1.0.24.tar.bz2",
        "7efd2685f7b327326dcfb85cee426d9b871fd70e22caa15bb68d595ce2a2b12a",
    ),
}
SOURCES = ("hamlib-4.7.1.tar.gz", "libusb-1.0.24.tar.bz2")
# Python's own parts that no station uses: windows, tests, its installer's.
LEFT_OUT = (
    *("Scripts", "include", "libs", "tcl", "Lib/site-packages"),
    *("Lib/ensurepip", "Lib/idlelib", "Lib/lib2to3", "Lib/msilib", "Lib/pydoc_data"),
    *("Lib/tkinter", "Lib/turtledemo", "Lib/turtle.py", "Lib/venv"),
    *("DLLs/_ctypes_test.pyd", "DLLs/_test*.pyd", "DLLs/_msi.pyd", "DLLs/_tkinter.pyd"),
    *("DLLs/tcl86t.dll", "DLLs/tk86t.dll"),
)
HAMLIB_PROGRAMS = ("rigctl.exe", "rigctld.exe", "*.dll")


def run(*command: str | Path, **more: str) -> str:
    env = {**os.environ, **more}
    done = subprocess.run(command, cwd=ROOT, env=env, check=True, stdout=subprocess.PIPE, text=True)
    return done.stdout


def fetch(name: str, folder: Path) -> Path:
    """The part, from ``folder`` if it is there already, and only if it is the one named."""
    url, sha256 = PARTS[name]
    path = folder / name
    if not path.is_file():
        print(f"fetching {url}", flush=True)
        with urllib.request.urlopen(url, timeout=60) as answer:
            path.write_bytes(answer.read())
    if hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
        path.unlink()
        raise SystemExit(f"build: {url} is not the file this script names; nothing was built")
    return path


def python_folder(parts: Path, into: Path, part: str, left_out: Sequence[str]) -> Path:
    with tarfile.open(fetch(part, parts)) as t:
        t.extractall(into, filter="data")
    python = into / "python"
    for name in left_out:
        found = list(python.glob(name))
        if not found:
            raise SystemExit(f"build: {name} is not in {part}")
        for path in found:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
    shutil.copy(fetch("python-license.rst", parts), python / "LICENSE-parts.rst")
    return python


def packages(site: Path, work: Path, platform: str, library: str) -> None:
    """The packages of uv.lock for a station on that platform, and Pyrsos with that modem
    library alone."""
    wanted = work / "requirements.txt"
    extras = ("--extra", "gateway", "--extra", "modem")
    project = ("--no-dev", "--no-emit-project")
    run("uv", "export", "-q", "--locked", *extras, *project, "-o", wanted)
    install = ("uv", "pip", "install", "-q", "--target", site, "--python-version", PYTHON)
    there = ("--python-platform", platform, "--link-mode", "copy")
    run(*install, *there, "--only-binary", ":all:", "--require-hashes", "-r", wanted)
    run("uv", "build", "-q", "--wheel", "--out-dir", work / "wheel")
    run(*install, *there, "--no-deps", *(work / "wheel").glob("*.whl"))
    shutil.rmtree(site / "bin", ignore_errors=True)  # commands for a terminal
    for tests in [p for p in (site / "numpy").rglob("tests") if p.is_dir()]:
        shutil.rmtree(tests)
    for other in (site / "pyrsos/adapters/datac/lib").glob("pyrsos-modem-*"):
        if other.name != library:
            other.unlink()


def hamlib_folder(parts: Path, into: Path) -> None:
    with zipfile.ZipFile(fetch("hamlib.zip", parts)) as z:
        z.extractall(into / "unpacked")
    (whole,) = (into / "unpacked").iterdir()
    (into / "hamlib/bin").mkdir(parents=True)
    for pattern in HAMLIB_PROGRAMS:
        for program in (whole / "bin").glob(pattern):
            shutil.copy(program, into / "hamlib/bin")
    for text in ("AUTHORS.txt", "COPYING.txt", "COPYING.LIB.txt", "LICENSE.txt"):
        shutil.copy(whole / text, into / "hamlib")
    shutil.rmtree(into / "unpacked")


def compiled(python: Path, library: str, place: str) -> None:
    """Python's byte code, made now: nothing is written into the installation later, and the
    first start is as fast as the next. The names in it are those of an installation in
    ``place``."""
    compiler = ("uv", "run", "--no-project", "--python", PYTHON, "python", "-m", "compileall")
    names = ("-s", str(python.parent), "-p", place)
    run(
        *compiler,
        "-q",
        "-j",
        "0",
        "--invalidation-mode",
        "unchecked-hash",
        *names,
        python / library,
    )


def commit() -> str:
    changed = " with changes" if run("git", "status", "--porcelain").strip() else ""
    return run("git", "rev-parse", "--short=12", "HEAD").strip() + changed


def version_of(release: str | None) -> str:
    """The version, which the tag of a release has to name."""
    version: str = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    if release not in (None, f"v{version}"):
        raise SystemExit(f"build: the tag {release} does not name version {version}")
    return version


def file_name(
    version: str, commit: str, release: str | None, name: str = "Pyrsos-Setup", kind: str = ".exe"
) -> str:
    between = "" if release else f"-{commit.replace(' ', '-')}"
    return f"{name}-{version}{between}{kind}"


def build(to: Path, keep: Path | None, release: str | None = None) -> Path:
    version = version_of(release)
    built_from = commit()
    out = to.resolve() / file_name(version, built_from, release)
    to.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        parts = keep or work / "parts"
        parts.mkdir(parents=True, exist_ok=True)
        whole = work / "whole"
        python = python_folder(parts, whole, "python.tar.gz", LEFT_OUT)
        site = python / "Lib/site-packages"
        packages(site, work, "x86_64-pc-windows-msvc", "pyrsos-modem-win32-AMD64.dll")
        hamlib_folder(parts, whole)
        compiled(python, "Lib", "Pyrsos")
        (whole / "pyrsos-commit.txt").write_text(built_from + "\n", "ascii")
        shutil.copy(HERE / "pyrsos.ico", whole)
        shutil.copy(ROOT / "LICENSE", whole / "LICENSE.txt")
        shutil.copy(HERE / "LICENSES-parts.txt", whole)
        names = (f"-DVERSION={version}", f"-DWHOLE={whole}", f"-DOUT={out}")
        run("makensis", "-V2", "-WX", "-INPUTCHARSET", "UTF8", *names, HERE / "pyrsos.nsi")
        with zipfile.ZipFile(to / "sources.zip", "w") as z:
            for name in SOURCES:
                z.write(fetch(name, parts), name)
    return out


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="tools/installer/build.py")
    p.add_argument("--to", type=Path, default=ROOT / "dist", help="where the installer goes")
    p.add_argument("--keep", type=Path, help="a folder that keeps what is fetched")
    p.add_argument("--release", metavar="TAG", help="the tag of the release it is for")
    args = p.parse_args(argv)
    out = build(args.to, args.keep and args.keep.resolve(), args.release)
    print(f"{out}: {out.stat().st_size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
