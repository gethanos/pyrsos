#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# The Pyrsos simulation demo in one line, on Linux and macOS:
#
#   curl -LsSf https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.sh | sh
#
# Installs uv if it is missing (with its own installer from astral.sh), clones
# Pyrsos into ~/pyrsos or updates that clone, installs it and starts the demo.
# Run it again to update. PYRSOS_DIR names another directory; PYRSOS_NO_DEMO=1
# stops before the demo starts. Everything runs as the user; nothing asks for
# root.

set -eu

say() { printf 'pyrsos: %s\n' "$*"; }
fail() {
    printf 'pyrsos: %s\n' "$*" >&2
    exit 1
}

main() {
    repo=https://github.com/gethanos/pyrsos.git
    dir=${PYRSOS_DIR:-"$HOME/pyrsos"}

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
    uv sync --extra gateway
    say "installed version $(git rev-parse --short=12 HEAD) in $dir"
    if [ "${PYRSOS_NO_DEMO:-}" = 1 ]; then
        say "start the demo with: cd $dir && uv run python -m pyrsos.demo"
        return 0
    fi
    say "starting the demo; stop it with Ctrl+C, start it again with: cd $dir && uv run python -m pyrsos.demo"
    exec uv run python -m pyrsos.demo
}

main "$@"
