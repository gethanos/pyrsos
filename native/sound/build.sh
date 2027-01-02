#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Builds the part of the sound on macOS that is not in Python (decision 0183).
#
#   sh native/sound/build.sh --shipped DIRECTORY
#       the library that comes with Pyrsos for Macs with Apple chips, byte for byte. Needs
#       uv, which runs the one compiler version it is made with; any computer can build it.
#   sh native/sound/build.sh OUTPUT
#       for this computer, by its own compiler ($CC, else cc): for the tests
set -eu
export LC_ALL=C
COMPILER=ziglang==0.13.0
FLAGS="-shared -std=gnu11 -O2 -Wall -Wextra -Werror -fvisibility=hidden"

usage() {
    sed -n 's/^#   sh /usage: sh /p' "$0" >&2
    exit 2
}
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cp "$here/cycle.c" "$work"

compile() { # OUTPUT COMPILER...: from inside the directory, so that no path gets in
    output=$1
    shift
    # shellcheck disable=SC2086 # several options
    (cd "$work" && "$@" $FLAGS -o library cycle.c -lm)
    cp "$work/library" "$output"
    echo "built $output"
}

if [ "${1:-}" = --shipped ]; then
    [ $# -eq 2 ] || usage
    mkdir -p "$2"
    compile "$2/pyrsos-sound-darwin-arm64.dylib" \
        uvx -q --from "$COMPILER" python -m ziglang cc -target aarch64-macos.11.0 -mcpu=baseline -s
else
    [ $# -eq 1 ] || usage
    # shellcheck disable=SC2086 # CC may hold options
    compile "$1" ${CC:-cc} -fPIC
fi
