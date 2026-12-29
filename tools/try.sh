#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Pyrsos in one line, on Linux and macOS. The simulation demo, no radio needed:
#
#   curl -LsSf https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.sh | sh
#
# A station with a real radio, on Linux, set up in the browser:
#
#   curl -LsSf https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.sh | sh -s station
#
# Installs uv if it is missing (with its own installer from astral.sh), clones
# Pyrsos into ~/pyrsos or updates that clone, installs it and starts the demo, or
# the gateway with the station file ~/pyrsos-station.toml: in setup mode while
# that file does not exist, from it once it does. Run it again to update.
# PYRSOS_DIR names another directory, PYRSOS_STATION another station file;
# PYRSOS_NO_START=1 stops before anything starts. Everything runs as the user, but for
# one thing: on Linux, git and Hamlib come from the distribution if they are missing, and
# sudo then asks for the password. The command is shown first.

set -eu

say() { printf 'pyrsos: %s\n' "$*"; }
fail() {
    printf 'pyrsos: %s\n' "$*" >&2
    exit 1
}

missing() { ! command -v "$1" >/dev/null 2>&1; }

as_root() { # not with this script's stdin, where the rest of it may be
    say "${sudo:+sudo }$*"
    $sudo "$@" </dev/null
}

# What comes from the distribution: git, and for a real radio Hamlib.
packages() {
    wanted=
    if missing git; then wanted=git; fi
    if [ "$mode" = station ] && missing rigctld; then wanted="$wanted hamlib"; fi
    [ -n "$wanted" ] || return 0
    sudo=sudo
    [ "$(id -u)" != 0 ] || sudo=
    if [ -n "$sudo" ] && missing sudo; then
        fail "this needs$(printf ' %s' $wanted) from your distribution, and there is no sudo here. \
Install it as root, then run this again."
    fi
    failed="this could not be installed; see the message above."
    say "installing$(printf ' %s' $wanted) from your distribution; it may ask for your password"
    if ! missing apt-get; then # Debian, Ubuntu, Raspberry Pi OS
        case "$wanted" in *hamlib) wanted="${wanted%hamlib}libhamlib-utils" ;; esac
        as_root apt-get update -q || say "going on with the lists of packages that are here"
        as_root apt-get install -y -q $wanted || fail "$failed"
    elif ! missing dnf; then # Fedora
        as_root dnf install -y $wanted || fail "$failed"
    elif ! missing pacman; then # Arch
        as_root pacman -S --needed --noconfirm $wanted || fail "$failed"
    else
        fail "this needs$(printf ' %s' $wanted). Install it with your package manager, then run this again."
    fi
    hash -r
    if missing git || { [ "$mode" = station ] && missing rigctld; }; then
        fail "the packages are installed, but git or Hamlib's rigctld is not found."
    fi
}

# A real radio needs Linux and access to serial ports.
station_ready() {
    [ "$(uname -s)" = Linux ] || fail "a station with a real radio runs on Linux for now. \
Without 'station', this starts the demo, which runs here."
    case " $(id -nG) " in
    *" dialout "* | *" uucp "*) ;;
    *) say "your user is not in the dialout (or uucp) group, which serial ports usually need:" \
        "sudo usermod -aG dialout $(id -un), then log out and in again." ;;
    esac
}

main() {
    repo=https://github.com/gethanos/pyrsos.git
    dir=${PYRSOS_DIR:-"$HOME/pyrsos"}
    station=${PYRSOS_STATION:-"$HOME/pyrsos-station.toml"}
    case "$station" in
    /*) ;;
    *) station="$PWD/$station" ;; # named from here; the gateway starts in the clone
    esac
    case "${1:-demo}" in
    demo) mode=demo ;;
    station)
        mode=station
        station_ready
        ;;
    *) fail "unknown choice '$1': nothing for the demo, or 'station' for a real radio." ;;
    esac

    packages

    if ! command -v uv >/dev/null 2>&1; then
        command -v curl >/dev/null 2>&1 || fail "curl is needed to install uv."
        say "installing uv (https://docs.astral.sh/uv/)"
        curl -LsSf https://astral.sh/uv/install.sh | sh
        PATH="${XDG_BIN_HOME:-$HOME/.local/bin}:$HOME/.cargo/bin:$PATH"
        export PATH
        command -v uv >/dev/null 2>&1 || fail "uv is installed but not found; open a new terminal and run this again."
    fi

    if [ -d "$dir/.git" ]; then
        case "$(git -C "$dir" remote get-url origin 2>/dev/null)" in
        *gethanos/pyrsos*) ;;
        *) fail "$dir is a clone of something else; set PYRSOS_DIR to another directory." ;;
        esac
        # A pull fast-forwards over uncommitted changes that do not conflict, so they
        # are looked for first; files git does not track are the tester's own.
        if [ -n "$(git -C "$dir" status --porcelain --untracked-files=no)" ]; then
            fail "$dir has changes of its own; update it yourself, or set PYRSOS_DIR to another directory."
        fi
        say "updating $dir"
        git -C "$dir" pull --ff-only || fail "$dir has commits of its own; update it yourself, \
or set PYRSOS_DIR to another directory."
    elif [ -e "$dir" ]; then
        fail "$dir exists and is not a Pyrsos clone; set PYRSOS_DIR to another directory."
    else
        say "cloning into $dir"
        git clone "$repo" "$dir"
    fi

    cd "$dir"
    if [ "$mode" = station ]; then
        uv sync --extra gateway --extra modem
    else
        uv sync --extra gateway
    fi
    say "installed version $(git rev-parse --short=12 HEAD) in $dir"
    if [ "$mode" = station ]; then
        set -- uv run python -m pyrsos.gateway "$station"
        what="the gateway"
    else
        set -- uv run python -m pyrsos.demo
        what="the demo"
    fi
    if [ "${PYRSOS_NO_START:-}" = 1 ]; then
        say "start $what with: cd $dir && $*"
        return 0
    fi
    say "starting $what; stop it with Ctrl+C, start it again with: cd $dir && $*"
    exec "$@"
}

main "$@"
