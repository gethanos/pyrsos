<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# The modem library

Pyrsos sends and receives through this library (decision 0135). It is codec2's OFDM modem with the modes
Pyrsos uses, reached by ten functions. It opens no device, file or socket and does not know of PTT.

**You need nothing from here on 64-bit Linux, x86-64 or ARM, on 64-bit Windows, or on a Mac with an Apple chip:** the built library
is in the package, in `src/pyrsos/adapters/datac/lib`.

| File | What it is |
| --- | --- |
| `codec2/` | The files of codec2 1.3.0 that the library needs, unchanged. LGPL-2.1; `kiss_fft` BSD |
| `codec2.patch` | What Pyrsos changes in them: a faster search for bursts, and a preamble for each mode. LGPL-2.1 |
| `pyrsos_modem.c`, `varicode.h` | The modes, the ten functions, and stand-ins for what the library leaves out |
| `exports.def`, `left_out_windows.c` | What only the library for Windows needs: the names it shows, and stand-ins that its linker asks for |
| `build.sh` | The build. Its first lines say how to use it |

**On another computer** with Linux, a C compiler and `patch`, from the directory of Pyrsos:

```bash
sh native/modem/build.sh ~/pyrsos-modem.so
export PYRSOS_CODEC2=~/pyrsos-modem.so
```

Start Pyrsos in the same terminal. 32-bit ARM has not been tested with this build.

**After a change here,** run `sh native/modem/build.sh --shipped src/pyrsos/adapters/datac/lib` and commit
the libraries with the change. CI builds them again and compares every byte. A change to a mode that is in
use changes what goes out on the air: the test with the stored waveform then fails.
