# SPDX-License-Identifier: AGPL-3.0-or-later
"""The one-line setup scripts (tools/try.sh, tools/try.ps1) update a clone only
when it has no changes of its own, against a local repository standing in for
GitHub and a stand-in for uv. try.sh runs on Linux and macOS, try.ps1 where
PowerShell is installed (GitHub's Ubuntu and Windows runners have it). try.sh
also sets up a station with a real radio, on Linux."""

import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
GIT = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org"]


def git(*args: str | Path, cwd: Path | None = None) -> str:
    done = subprocess.run(
        [*GIT, *map(str, args)], cwd=cwd, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


@pytest.fixture
def world(tmp_path: Path) -> dict[str, Path]:
    """A repository at a path naming gethanos/pyrsos, a clone of it, and one more
    commit upstream for the clone to pull."""
    upstream = tmp_path / "gethanos" / "pyrsos.git"
    git("init", "-q", "--bare", "-b", "main", upstream)
    work = tmp_path / "work"
    git("clone", "-q", upstream, work)
    (work / "a.txt").write_text("one\n", encoding="utf-8")
    git("add", "a.txt", cwd=work)
    git("commit", "-q", "-m", "first", cwd=work)
    git("push", "-q", "origin", "HEAD:main", cwd=work)
    clone = tmp_path / "pyrsos"
    git("clone", "-q", upstream, clone)
    (work / "b.txt").write_text("two\n", encoding="utf-8")
    git("add", "b.txt", cwd=work)
    git("commit", "-q", "-m", "second", cwd=work)
    git("push", "-q", "origin", "HEAD:main", cwd=work)
    bin_dir = tmp_path / "bin"  # a uv that installs nothing
    bin_dir.mkdir()
    if sys.platform == "win32":
        (bin_dir / "uv.cmd").write_text("@exit /b 0\r\n", encoding="utf-8")
    else:
        uv = bin_dir / "uv"
        uv.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        uv.chmod(0o755)
    return {"clone": clone, "bin": bin_dir, "home": tmp_path}


def environment(world: dict[str, Path]) -> dict[str, str]:
    return {
        **os.environ,
        "PATH": f"{world['bin']}{os.pathsep}{os.environ['PATH']}",
        "PYRSOS_DIR": str(world["clone"]),
        "PYRSOS_NO_START": "1",
        "HOME": str(world["home"]),
    }


def powershell() -> str | None:
    return shutil.which("pwsh") or shutil.which("powershell")


def run_sh(
    world: dict[str, Path],
    *args: str,
    path: str | None = None,
    cwd: Path | None = None,
    **extra: str,
) -> subprocess.CompletedProcess[str]:
    env = {**environment(world), **extra}
    if path is not None:
        env["PATH"] = path
    sh = shutil.which("sh")
    assert sh is not None
    return subprocess.run(
        [sh, str(ROOT / "tools" / "try.sh"), *args],
        env=env,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=120,
    )


def run_ps1(
    world: dict[str, Path], *args: str, cwd: Path | None = None, **extra: str
) -> subprocess.CompletedProcess[str]:
    shell = powershell()
    assert shell is not None
    return subprocess.run(
        [
            shell,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT / "tools" / "try.ps1"),
            *args,
        ],
        env={**environment(world), **extra},
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=120,
    )


def run_ps1_through_iex(world: dict[str, Path]) -> subprocess.CompletedProcess[str]:
    """As the one-line command runs it: the script's text through iex."""
    shell = powershell()
    assert shell is not None
    script = str(ROOT / "tools" / "try.ps1").replace("'", "''")
    return subprocess.run(
        [
            shell,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            f"Get-Content -Raw '{script}' | iex",
        ],
        env=environment(world),
        capture_output=True,
        text=True,
        timeout=120,
    )


Runner = Callable[[dict[str, Path]], subprocess.CompletedProcess[str]]
# try.sh is for Linux and macOS; Windows runs try.ps1, even where Git's sh is installed.
needs_sh = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("sh") is None, reason="try.sh is for Linux and macOS"
)
needs_ps = pytest.mark.skipif(powershell() is None, reason="needs PowerShell")
RUNNERS = [
    pytest.param(run_sh, marks=needs_sh, id="try.sh"),
    pytest.param(run_ps1, marks=needs_ps, id="try.ps1"),
    pytest.param(run_ps1_through_iex, marks=needs_ps, id="try.ps1-iex"),
]


@pytest.mark.parametrize("run", RUNNERS)
def test_a_clean_clone_is_updated(world: dict[str, Path], run: Runner) -> None:
    done = run(world)
    assert done.returncode == 0, done.stdout + done.stderr
    assert (world["clone"] / "b.txt").exists()


@pytest.mark.parametrize("run", RUNNERS)
def test_an_uncommitted_change_stops_the_update(world: dict[str, Path], run: Runner) -> None:
    edited = world["clone"] / "a.txt"
    edited.write_text("mine\n", encoding="utf-8")
    before = git("rev-parse", "HEAD", cwd=world["clone"])
    done = run(world)
    assert done.returncode != 0, done.stdout + done.stderr
    assert "changes of its own" in done.stdout + done.stderr
    assert edited.read_text(encoding="utf-8") == "mine\n"
    assert git("rev-parse", "HEAD", cwd=world["clone"]) == before  # nothing pulled
    assert not (world["clone"] / "b.txt").exists()


@pytest.mark.parametrize("run", RUNNERS)
def test_files_git_does_not_track_do_not_stop_it(world: dict[str, Path], run: Runner) -> None:
    (world["clone"] / "notes.txt").write_text("mine\n", encoding="utf-8")
    done = run(world)
    assert done.returncode == 0, done.stdout + done.stderr
    assert (world["clone"] / "b.txt").exists()
    assert (world["clone"] / "notes.txt").read_text(encoding="utf-8") == "mine\n"


@pytest.mark.parametrize("run", RUNNERS)
def test_a_commit_of_its_own_stops_the_update(world: dict[str, Path], run: Runner) -> None:
    (world["clone"] / "c.txt").write_text("mine\n", encoding="utf-8")
    git("add", "c.txt", cwd=world["clone"])
    git("commit", "-q", "-m", "mine", cwd=world["clone"])
    done = run(world)
    assert done.returncode != 0, done.stdout + done.stderr
    assert "commits of its own" in done.stdout + done.stderr
    assert not (world["clone"] / "b.txt").exists()


# ------------------------------------------------- a station with a real radio

linux_sh = pytest.mark.skipif(
    sys.platform != "linux" or shutil.which("sh") is None, reason="a real radio is Linux only"
)


@linux_sh
def test_station_installs_and_names_the_gateway_with_its_station_file(
    world: dict[str, Path],
) -> None:
    rigctld = world["bin"] / "rigctld"  # Hamlib, as far as the script looks
    rigctld.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    rigctld.chmod(0o755)
    done = run_sh(world, "station")
    assert done.returncode == 0, done.stdout + done.stderr
    assert (world["clone"] / "b.txt").exists()
    station = world["home"] / "pyrsos-station.toml"
    assert f"uv run python -m pyrsos.gateway {station}" in done.stdout


@linux_sh
def test_a_station_file_named_relatively_is_named_from_where_the_line_runs(
    world: dict[str, Path], tmp_path: Path
) -> None:
    # The gateway starts in the clone; a relative PYRSOS_STATION still means the
    # file beside the operator, not one in the clone.
    rigctld = world["bin"] / "rigctld"
    rigctld.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    rigctld.chmod(0o755)
    here = tmp_path / "here"
    here.mkdir()
    done = run_sh(world, "station", cwd=here, PYRSOS_STATION="mine.toml")
    assert done.returncode == 0, done.stdout + done.stderr
    assert f"pyrsos.gateway {here / 'mine.toml'}" in done.stdout


def bare(world: dict[str, Path]) -> Path:
    """A folder with the tools the script uses, and a sudo that notes what it is asked and
    installs a rigctld and a git that do nothing; no Hamlib and no git but these."""
    folder = world["home"] / "bare"
    folder.mkdir()
    for tool in ("sh", "uname", "cat", "ln"):
        found = shutil.which(tool)
        assert found is not None
        (folder / tool).symlink_to(found)
    (folder / "uv").symlink_to(world["bin"] / "uv")
    write_program(
        folder / "id", "case $1 in -u) echo 1000;; -nG) echo a dialout;; *) echo me;; esac"
    )
    real = shutil.which("git")
    write_program(
        folder / "sudo",
        f'echo "$*" >> {world["home"]}/asked; cat; [ ! -e {world["home"]}/refused ] || exit 1\n'
        'case "$*" in *update*) exit 1 ;; esac\n'
        f"ln -sf {real} {folder}/git; ln -sf {folder}/uv {folder}/rigctld",
    )
    return folder


def write_program(path: Path, text: str) -> None:
    path.write_text(f"#!/bin/sh\n{text}\n", encoding="utf-8")
    path.chmod(0o755)


INSTALLS = {
    "apt-get": ["apt-get update -q", "apt-get install -y -q git libhamlib-utils"],
    "dnf": ["dnf install -y git hamlib"],
    "pacman": ["pacman -S --needed --noconfirm git hamlib"],
}


@linux_sh
@pytest.mark.parametrize("manager", INSTALLS)
def test_station_gets_what_is_missing_from_the_distribution(
    world: dict[str, Path], manager: str
) -> None:
    folder = bare(world)
    write_program(folder / manager, "exit 0")
    done = run_sh(world, "station", path=str(folder))
    assert done.returncode == 0, done.stdout + done.stderr
    assert (world["home"] / "asked").read_text().splitlines() == INSTALLS[manager]
    assert f"sudo {INSTALLS[manager][-1]}" in done.stdout  # said before it is done
    assert (world["clone"] / "b.txt").exists()
    (world["home"] / "asked").unlink()
    assert run_sh(world, "station", path=str(folder)).returncode == 0
    assert not (world["home"] / "asked").exists()  # everything is there: no password


@linux_sh
def test_the_demo_wants_no_hamlib_and_a_refusal_stops_it(world: dict[str, Path]) -> None:
    folder = bare(world)
    write_program(folder / "dnf", "exit 0")
    (world["home"] / "refused").touch()
    done = run_sh(world, path=str(folder))
    assert done.returncode != 0 and "could not be installed" in done.stderr
    assert (world["home"] / "asked").read_text() == "dnf install -y git\n"
    assert not (world["clone"] / "b.txt").exists()  # nothing pulled


@linux_sh
def test_without_a_known_package_manager_it_says_what_is_missing(world: dict[str, Path]) -> None:
    done = run_sh(world, "station", path=str(bare(world)))
    assert done.returncode != 0 and "this needs git hamlib" in done.stderr


def with_hamlib(world: dict[str, Path]) -> str:
    """LOCALAPPDATA with a Hamlib that the script finds there already."""
    folder = world["home"] / "local" / "Pyrsos" / "hamlib-w64-4.7.1" / "bin"
    folder.mkdir(parents=True)
    (folder / "rigctld.exe").write_bytes(b"")
    return str(world["home"] / "local")


@needs_ps
def test_a_station_on_windows_names_the_gateway_with_its_station_file(
    world: dict[str, Path], tmp_path: Path
) -> None:
    here = tmp_path / "here"
    here.mkdir()
    for given, station in (
        (str(tmp_path / "mine.toml"), tmp_path / "mine.toml"),
        ("mine.toml", here / "mine.toml"),  # from where the line runs, not in the clone
    ):
        done = run_ps1(
            world, "station", cwd=here, LOCALAPPDATA=with_hamlib(world), PYRSOS_STATION=given
        )
        assert done.returncode == 0, done.stdout + done.stderr
        assert f'uv run python -m pyrsos.gateway "{station}"' in done.stdout
        shutil.rmtree(world["home"] / "local")
    assert (world["clone"] / "b.txt").exists()


@needs_ps
def test_an_unknown_choice_stops_on_windows(world: dict[str, Path]) -> None:
    done = run_ps1(world, "stations")
    assert done.returncode != 0 and "unknown choice 'stations'" in done.stdout + done.stderr
    assert not (world["clone"] / "b.txt").exists()


@needs_sh
def test_an_unknown_choice_stops(world: dict[str, Path]) -> None:
    done = run_sh(world, "stations")
    assert done.returncode != 0 and "unknown choice 'stations'" in done.stderr
    assert not (world["clone"] / "b.txt").exists()
