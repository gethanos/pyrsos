#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Builds the ARDOP modem of ardopcf (MIT licence) as a library, for the test
# modem in src/pyrsos/adapters/ardop (decision 0121). Linux; needs a C compiler and git.
#
#   sh tools/ardop/build.sh OUTPUT.so [SOURCE]
#
# SOURCE is a copy of ardopcf at the commit below; without it, it is fetched.
# Then: export PYRSOS_ARDOP=OUTPUT.so
set -eu
COMMIT=e27af046c04f973ed8958a219844f655ead6c419
REPOSITORY=https://github.com/pflarue/ardop.git

output=$1
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
if [ $# -ge 2 ]; then
    source=$2
else
    source=$work/ardopcf
    git init -q "$source"
    git -C "$source" fetch -q --depth 1 "$REPOSITORY" "$COMMIT"
    git -C "$source" checkout -q FETCH_HEAD
fi
if [ "$(git -C "$source" rev-parse HEAD)" != "$COMMIT" ]; then
    echo "$source is not at commit $COMMIT" >&2
    exit 1
fi

compile() { # NAME FILE [OPTION...]
    name=$1 file=$2
    shift 2
    ${CC:-cc} -O2 -fPIC -fvisibility=hidden -fno-builtin-printf -fno-builtin-puts -w \
        -I"$source/src" -I"$source/lib" "$@" -c "$file" -o "$work/$name.o"
}

# The modem, and nothing that opens a sound card, a serial port or a socket.
for name in ARDOPC ARQ BusyDetect FFT Locator Modulate Packed6 RXO SoundInput StationId \
    ardopSampleArrays noise sdft; do
    compile "$name" "$source/src/common/$name.c"
done
# pyrsos_ardop.c has its own function in place of this one.
compile FEC "$source/src/common/FEC.c" -DProcessRcvdFECDataFrame=ardopcf_ProcessRcvdFECDataFrame
compile rrs "$source/lib/rockliff/rrs.c"
compile pyrsos_ardop "$here/pyrsos_ardop.c"
compile stubs "$here/stubs.c"
${CC:-cc} -shared -Wl,-z,defs -o "$output" "$work"/*.o -lm
# The library must have no way to a device, a network, a file or a radio.
if nm -D --undefined-only "$output" | grep -E ' (open|fopen|creat|write|ioctl|socket|connect|send|system|popen|exec|fork|dlopen)' >&2; then
    echo "$output can reach something outside itself" >&2
    rm -f "$output"
    exit 1
fi
echo "built $output from ardopcf $COMMIT"
