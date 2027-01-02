# SPDX-License-Identifier: AGPL-3.0-or-later
"""Builds Pyrsos.app for Macs with Apple chips (decision 0184).

    uv run python -m tools.installer.mac [--to dist] [--keep FOLDER] [--release TAG]

``Pyrsos-VERSION.dmg`` for a release, and with the commit in its name between releases. The app
has a Python for macOS, the packages of ``uv.lock`` for a station, Pyrsos, Hamlib, and the small
program of ``mac/app.c`` that macOS starts. What is fetched is named in ``build.py`` with its
SHA-256; Hamlib and the program are compiled here, by the compiler that also makes the modem's
library. ``--folder`` stops when the app is put together, which any computer with ``uv``, git
and ``make`` can do. Signing it and the disk image need macOS."""

from __future__ import annotations

import argparse
import os
import plistlib
import shutil
import sys
import tarfile
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from subprocess import CalledProcessError

from pyrsos.start_menu import TEXTS
from tools.installer.build import (
    HERE,
    ROOT,
    commit,
    compiled,
    fetch,
    file_name,
    packages,
    python_folder,
    run,
    version_of,
)
from tools.installer.deb import LEFT_OUT, LIB

MAC = HERE / "mac"
IDENTIFIER = "me.sv1teu.pyrsos"
OLDEST = "11.0"  # what its parts are made for
COMPILER = "ziglang==0.13.0"  # as in native/modem/build.sh
TARGET = ("-target", f"aarch64-macos.{OLDEST}", "-mcpu=baseline")
HAMLIB = "hamlib-4.7.1"
HAMLIB_WITHOUT = (  # a station reaches its radio over a serial port alone
    *("--disable-shared", "--enable-static", "--disable-winradio"),
    *("--without-libusb", "--without-readline", "--without-cxx-binding"),
)
MICROPHONE = (
    "Pyrsos hears your radio through its sound card. macOS counts every sound card's input as a"
    " microphone."
)
MICROPHONE_IN = {
    "el": "Το Pyrsos ακούει τον ασύρματό σας μέσω της κάρτας ήχου του. Το macOS θεωρεί μικρόφωνο"
    " κάθε είσοδο κάρτας ήχου.",
    "es": "Pyrsos oye su radio a través de su tarjeta de sonido. macOS considera micrófono la"
    " entrada de cualquier tarjeta de sonido.",
}


def info(version: str) -> dict[str, object]:
    """What macOS reads about the app."""
    return {
        "CFBundleIdentifier": IDENTIFIER,
        "CFBundleName": "Pyrsos",
        "CFBundleExecutable": "Pyrsos",
        "CFBundleIconFile": "pyrsos",
        "CFBundlePackageType": "APPL",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": version,
        "CFBundleDevelopmentRegion": "en",
        "CFBundleLocalizations": ["en", *TEXTS],
        "LSApplicationCategoryType": "public.app-category.utilities",
        "LSMinimumSystemVersion": OLDEST,
        "LSMultipleInstancesProhibited": True,
        "NSHighResolutionCapable": True,
        "NSMicrophoneUsageDescription": MICROPHONE,
    }


def strings(texts: dict[str, str]) -> bytes:
    """A .strings file, which may also be a property list."""
    return plistlib.dumps(texts)


def compiler(folder: Path) -> dict[str, str]:
    """The compiler for a Mac as programs of their own, which Hamlib's scripts call."""
    tools = {}
    for name, what in (("CC", ("cc", *TARGET)), ("AR", ("ar",)), ("RANLIB", ("ranlib",))):
        command = " ".join(("uvx -q --from", COMPILER, "python -m ziglang", *what))
        tools[name] = str(folder / name.lower())
        Path(tools[name]).write_text(f'#!/bin/sh\nexec {command} "$@"\n')
        Path(tools[name]).chmod(0o755)
    return tools


def hamlib(parts: Path, work: Path, tools: dict[str, str], into: Path) -> None:
    with tarfile.open(fetch(f"{HAMLIB}.tar.gz", parts)) as t:
        t.extractall(work, filter="data")
    source, log = work / HAMLIB, work / "hamlib.log"
    flags = "CFLAGS=-O2", "LDFLAGS=-s", *(f"{k}={v}" for k, v in tools.items())
    jobs = f"-j{os.cpu_count() or 1}"
    configure = ("./configure", "-q", "--host=aarch64-apple-darwin", *HAMLIB_WITHOUT, *flags)
    try:
        for command in (
            f"cd '{source}' && {' '.join(configure)}",
            f"make -s {jobs} -C '{source}'",
        ):
            run("sh", "-c", f"{{ {command}; }} >>'{log}' 2>&1")
    except CalledProcessError:
        print(log.read_text(errors="replace")[-4_000:], file=sys.stderr)
        raise
    (into / "bin").mkdir(parents=True)
    for program in ("rigctl", "rigctld"):
        shutil.copy(source / "tests" / program, into / "bin")
    for text in ("AUTHORS", "COPYING", "COPYING.LIB", "LICENSE"):
        shutil.copy(source / text, into / f"{text}.txt")


def put_together(into: Path, work: Path, parts: Path, version: str) -> Path:
    """Pyrsos.app in ``into``, not signed yet."""
    app = into / "Pyrsos.app"
    inside = app / "Contents"
    place = inside / "Resources"
    python = python_folder(parts, place, "python-macos-arm64.tar.gz", LEFT_OUT)
    packages(
        python / LIB / "site-packages",
        work,
        "aarch64-apple-darwin",
        "pyrsos-modem-darwin-arm64.dylib",
    )
    compiled(python, LIB, "Pyrsos.app")
    tools = compiler(work)
    hamlib(parts, work, tools, place / "hamlib")
    (inside / "MacOS").mkdir()
    warnings = ("-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror", "-s")
    run(tools["CC"], *warnings, "-o", inside / "MacOS/Pyrsos", MAC / "app.c")
    (inside / "Info.plist").write_bytes(plistlib.dumps(info(version)))
    for language in ("en", *TEXTS):
        folder = place / f"{language}.lproj"
        folder.mkdir()
        texts = TEXTS.get(language) or {text: text for text in TEXTS["el"]}
        (folder / "Localizable.strings").write_bytes(strings(texts))
        microphone = {"NSMicrophoneUsageDescription": MICROPHONE_IN.get(language, MICROPHONE)}
        (folder / "InfoPlist.strings").write_bytes(strings(microphone))
    (place / "pyrsos-commit.txt").write_text(commit() + "\n", "ascii")
    shutil.copy(MAC / "pyrsos.icns", place)
    shutil.copy(ROOT / "LICENSE", place / "LICENSE.txt")
    shutil.copy(MAC / "LICENSES-parts.txt", place)
    return app


def image(folder: Path, out: Path) -> None:
    """The disk image with the app in ``folder``, signed without a certificate: macOS runs
    nothing on these Macs that is not signed at all, and calls an app damaged whose parts are
    signed and the whole is not."""
    app = folder / "Pyrsos.app"
    run("codesign", "--force", "--sign", "-", app)
    run("codesign", "--verify", "--deep", "--strict", app)
    (folder / "Applications").symlink_to("/Applications")
    for left in range(4, -1, -1):
        try:
            run(
                *("hdiutil", "create", "-quiet", "-ov", "-volname", "Pyrsos", "-fs", "HFS+"),
                *("-format", "UDZO", "-srcfolder", folder, out),
            )
            return
        except CalledProcessError:  # the system's own search may hold the new disk a moment
            if not left:
                raise
            time.sleep(5)


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m tools.installer.mac")
    p.add_argument("--to", type=Path, default=ROOT / "dist", help="where the disk image goes")
    p.add_argument("--keep", type=Path, help="a folder that keeps what is fetched")
    p.add_argument("--release", metavar="TAG", help="the tag of the release it is for")
    p.add_argument("--folder", action="store_true", help="the app alone, not signed")
    args = p.parse_args(argv)
    if not args.folder and sys.platform != "darwin":
        p.error("the disk image needs macOS; --folder makes the app alone")
    version = version_of(args.release)
    args.to.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        parts = args.keep.resolve() if args.keep else work / "parts"
        parts.mkdir(parents=True, exist_ok=True)
        if args.folder:
            print(put_together(args.to.resolve(), work, parts, version))
            return 0
        out = args.to.resolve() / file_name(version, commit(), args.release, "Pyrsos", ".dmg")
        put_together(work / "image", work, parts, version)
        image(work / "image", out)
    print(f"{out}: {out.stat().st_size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
