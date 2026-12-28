<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0151 The modem library on Windows

- Task: T7.20, the first part of Windows on real radios (decision 0095)
- Status: accepted
- Wire impact: none

## Context

The modem library comes with Pyrsos for Linux (decision 0135). A station on Windows needs it too, and few computers with Windows have a C
compiler.

## Decisions

1. **The package has the library for 64-bit Windows on x86-64,** `pyrsos-modem-win32-AMD64.dll`, 0.5 MB, beside those for Linux. It is
   made from the same source, with the same version of the same compiler and the same options. It needs only what Windows 10 and 11
   have.
2. **It too can be checked by anyone, byte for byte.** A library for Windows holds the time it was made; the build gives it a fixed one.
   CI builds all three again for every pull request and refuses a difference. Those for Linux are the same bytes as before.
3. **Only the ten functions are visible,** as on Linux; `exports.def` lists them.
4. **Seventeen functions of modes that the library does not have are stand-ins.** What calls them is removed from the library, but the
   linker for Windows wants their names. They are in `left_out_windows.c`, and none is ever called.
5. **CI runs the modem's tests on Windows,** with the shipped library: the stored waveform, bursts received whole and in pieces, and the
   adapter on the bench.

## Limits

- No sound card and no radio is used on Windows yet. The gateway there still runs the simulation only.
- Windows on ARM has no library of its own.
