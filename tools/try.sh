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
# PYRSOS_NO_START=1 stops before anything starts. Everything runs as the user;
# nothing asks for root.

set -eu

say() { printf 'pyrsos: %s\n' "$*"; }
fail() {
    printf 'pyrsos: %s\n' "$*" >&2
    exit 1
}

# A real radio needs Linux, Hamlib and access to serial ports; looked for before
# anything is installed.
station_ready() {
    [ "$(uname -s)" = Linux ] || fail "a station with a real radio runs on Linux for now. \
Without 'station', this starts the demo, which runs here."
    command -v rigctld >/dev/null 2>&1 || fail "Hamlib is needed: sudo apt install libhamlib-utils \
(Debian, Ubuntu, Raspberry Pi OS), sudo dnf install hamlib (Fedora) or sudo pacman -S hamlib (Arch), \
then run this again."
    case " $(id -nG) " in
    *" dialout "* | *" uucp "*) ;;
    *) say "your user is not in the dialout (or uucp) group, which serial ports usually need:" \
        "sudo usermod -aG dialout $(id -un), then log out and in again." ;;
    esac
    PATH="$PATH:/sbin:/usr/sbin" ldconfig -p 2>/dev/null | grep -q libcodec2 ||
        say "for messages over the radio, install the codec2 library, 1.2.0 or later:" \
            "sudo apt install libcodec2-1.2 (Debian 13, Ubuntu 24.04), sudo dnf install codec2 (Fedora)" \
            "or sudo pacman -S codec2 (Arch)."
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

    command -v git >/dev/null 2>&1 || fail "git is needed. Install it with your package manager \
(for example sudo apt install git, sudo dnf install git or sudo pacman -S git), then run this again."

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
