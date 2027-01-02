#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Builds the modem library of Pyrsos (decision 0135) from the files beside this
# script; nothing is fetched but the compiler below, and that only for --shipped.
#
#   sh native/modem/build.sh OUTPUT.so
#       for this computer with Linux, by its own compiler ($CC, else cc). Then
#       export PYRSOS_CODEC2=OUTPUT.so
#   sh native/modem/build.sh --shipped DIRECTORY
#       the libraries that come with Pyrsos, for every platform, byte for byte.
#       Needs uv, which runs the one compiler version they are made with.
#   sh native/modem/build.sh --upstream
#       compares codec2/ with the release it was taken from. Needs git and network.
#
# codec2/ holds the files of codec2 1.3.0 that the library needs, unchanged;
# codec2.patch holds what Pyrsos changes in them.
set -eu
export LC_ALL=C             # the order of the files
export SOURCE_DATE_EPOCH=1  # the time that a library for Windows says it was made
REPOSITORY=https://github.com/drowe67/codec2.git
COMMIT=78bad410515690eac071865dd564f1cf1c44f8db # tag 1.3.0
COMPILER=ziglang==0.13.0
PLATFORMS="x86_64 aarch64" # of Linux

usage() {
    sed -n 's/^#   sh /usage: sh /p' "$0" >&2
    exit 2
}
[ $# -ge 1 ] || usage
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

if [ "$1" = --upstream ]; then
    git init -q "$work/upstream"
    git -C "$work/upstream" fetch -q --depth 1 "$REPOSITORY" "$COMMIT"
    git -C "$work/upstream" checkout -q FETCH_HEAD
    for file in "$here"/codec2/*; do
        name=$(basename "$file")
        [ "$name" = COPYING ] || name=src/$name
        cmp "$file" "$work/upstream/$name"
    done
    echo "codec2/ is as in codec2 $COMMIT"
    exit
fi

cp "$here"/codec2/*.[ch] "$here"/*.[ch] "$here"/exports.def "$work"
patch -s -p1 -d "$work" <"$here/codec2.patch"
mkdir "$work/codec2"
: >"$work/codec2/version.h" # codec2's build makes it; nothing here reads it
# Nothing else is visible, so that no other library in the process takes its place.
echo '{ global: pyrsos_modem_*; local: *; };' >"$work/exports"
ELF="-fPIC -Wl,-z,defs -Wl,--version-script=exports"

compile() { # OUTPUT COMPILER...: from inside the directory, so that no path gets in
    output=$1
    shift
    (cd "$work" && "$@" -shared -std=gnu11 -O3 -ffp-contract=off -w \
        -fvisibility=hidden -ffunction-sections -fdata-sections -Wl,--gc-sections \
        -s -D_GNU_SOURCE -UNDEBUG -DGIT_HASH=__FILE__ \
        -DFREEDV_MODE_EN_DEFAULT=0 -DFREEDV_MODE_DATA_CUSTOM_EN=1 \
        -I. -o library ./*.c -lm)
    cp "$work/library" "$output"
    echo "built $output"
}

if [ "$1" = --shipped ]; then
    [ $# -eq 2 ] || usage
    mkdir -p "$2"
    for platform in $PLATFORMS; do
        compile "$2/pyrsos-modem-linux-$platform.so" \
            uvx -q --from "$COMPILER" python -m ziglang cc \
            -target "$platform-linux-gnu.2.17" -mcpu=baseline $ELF
    done
    # Under Python's names for 64-bit Windows; exports.def says what is visible there.
    compile "$2/pyrsos-modem-win32-AMD64.dll" \
        uvx -q --from "$COMPILER" python -m ziglang cc \
        -target x86_64-windows-gnu -mcpu=baseline ./exports.def
    # For Macs with Apple chips, which load only signed files: the compiler signs it. There
    # a library finds its own functions first, so that hiding the others is enough.
    compile "$2/pyrsos-modem-darwin-arm64.dylib" \
        uvx -q --from "$COMPILER" python -m ziglang cc \
        -target aarch64-macos.11.0 -mcpu=baseline
else
    [ $# -eq 1 ] || usage
    # shellcheck disable=SC2086 # CC may hold options
    compile "$1" ${CC:-cc} $ELF
fi
