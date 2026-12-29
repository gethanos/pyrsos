<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Pyrsos 🔥

**An open protocol for data over amateur HF radio: one shared layer between independent modems and the applications that use them.**

Project homepage: [pyrsos.sv1teu.me](https://pyrsos.sv1teu.me) · By SV1TEU

Pyrsos in ten minutes: [watch the film](https://pyrsos.sv1teu.me/film/), with narration and
captions in six languages.

Today an HF data application is usually built together with one specific modem, and the hard
parts (finding stations, sessions, reliable delivery) are written again for each one. Pyrsos
provides them once, as an open transport any application can use and any openly described
modem can carry. Open specification, golden test vectors for independent implementations, and
a reference implementation under the AGPL.

## How it fits together

Pyrsos sits in the middle of three layers:

- **Applications** own meaning: what a message or a file is. Pyrsos-IM, the messaging in the
  demo, is the first; anyone can build others.
- **The Pyrsos transport** owns delivery: finding stations, sessions, channels, reliable
  records, datagrams, flow control and recovery.
- **Link profiles and adapters** own the air: any modem whose waveform is openly described can
  carry Pyrsos.

The [specification](docs/spec/pyrsos-spec-v1.0.md) defines the middle layer and its contracts
with the other two; the [homepage](https://pyrsos.sv1teu.me) explains the ideas behind it.

![The gateway's page with Pyrsos-IM: the band, Tune, Pause and Stop, a conversation with another station, and QSY](docs/images/gateway.png)

*The gateway's page with Pyrsos-IM, the first application built on Pyrsos, as it looks beside a radio. The two
stations and the radio in this picture are simulated.*

## Try it

One line installs Pyrsos and starts it. Run the same line again to update.

### With a radio: set up a station (Linux)

Read [TESTING.md](TESTING.md) first: it explains what setup does to the radio and how to report
your results. Connect the radio by USB, switch it on and connect an antenna or a dummy load. Install
[Hamlib](https://hamlib.github.io/) from your distribution (`sudo apt install libhamlib-utils`
on Debian, Ubuntu and Raspberry Pi OS, `sudo dnf install hamlib` on Fedora,
`sudo pacman -S hamlib` on Arch). Then, in a terminal:

```bash
curl -LsSf https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.sh | sh -s station
```

It starts the gateway in setup mode and prints an address and a setup code. Open the address in
a browser on the same computer, or through the SSH tunnel it shows, type the code, choose your
radio, enter your callsign and press **Set up**. The gateway tests the radio and starts the
station, which keeps its settings in `~/pyrsos-station.toml`; the same line starts it from then
on.

**The modem** is part of setup when the radio's sound card is connected. It comes with Pyrsos for
64-bit Linux, on PCs and on the Raspberry Pi. Choose a band, and the gateway sets the radio's
frequency and data mode and finds the receive level. The transmit level starts very low: check it
under **Status**. The modem is experimental: make your first tests at low power into a dummy load.

On that computer the page needs no sign-in. For a phone or another computer at home, open the gateway to
your network and make a token, both on the page under **Status**, **Advanced** ([how](TESTING.md#other-devices)).

### Without a radio: two stations on one computer

If you have no radio at hand, or want to see Pyrsos-IM at work first, the demo runs the
messaging application on two gateways, DEMO1 and DEMO2, each with its own store and web
interface, linked by the simulator. Nothing is transmitted.

On Linux or macOS, in a terminal:

```bash
curl -LsSf https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.sh | sh
```

On Windows, in PowerShell:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.ps1 | iex"
```

Open the two addresses it prints, press **Connect** and write. The
interface's **Help** explains the rest.

Both lines install [uv](https://docs.astral.sh/uv/) if it is missing (on Windows also git, with
winget), and clone Pyrsos into `pyrsos` in your home directory. On Linux they need git, which
they ask you to install if it is missing. To read a script before running it, open its address
in a browser: [try.sh](tools/try.sh), [try.ps1](tools/try.ps1).

### Step by step

You need git, [uv](https://docs.astral.sh/uv/) and Python 3.12 or later, which uv downloads if it is missing.

```bash
git clone https://github.com/gethanos/pyrsos.git && cd pyrsos
uv sync --extra gateway
uv run python -m pyrsos.demo                              # the demo
uv run python -m pyrsos.gateway ~/pyrsos-station.toml     # or a station with a real radio
```

On Windows, use PowerShell. Install git, from [git-scm.com](https://git-scm.com/downloads/win)
or with `winget install --id Git.Git -e`, and uv:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Then open a new PowerShell window and run the commands one per line, since the `&&` above needs
PowerShell 7 and Windows comes with 5.1:

```powershell
git clone https://github.com/gethanos/pyrsos.git
cd pyrsos
uv sync --extra gateway
uv run python -m pyrsos.demo
```

The demo is checked on Linux and Windows in CI and should run on macOS. A station with a real
radio runs on Linux, and on Windows with `main`, which no release has yet
([how](TESTING.md#station-setup-with-your-radio-windows)). In the demo, `--loss 0.2`
makes the simulated band lose a fifth of all bursts, to watch retries at work; `--fresh` starts
with empty stores. [TESTING.md](TESTING.md) has things to try and how to report what you find.

## Where it stands

The latest release is [0.3.0](docs/releases/v0.3.0.md), experimental: the first with a modem, next to
a real radio on Linux.

| | |
| --- | --- |
| **Protocol** | Sessions, reliable records, datagrams, flow control and recovery work, tested over thousands of simulated runs. Two independent codecs, in Python and Rust, agree on every golden vector |
| **Pyrsos-IM** | Messaging between two gateways, with a web interface in English and Greek and an API. The operator answers calls, or lets the station do it, and can let it send a beacon now and then, so that others see it is there. Each message is stored once, across lost links and restarts |
| **Station setup** | In the browser or a terminal, on Linux, and on Windows with `main`: choose the radio, enter the callsign, press **Set up**. 23 radio profiles, and any other radio Hamlib supports by hand. Verified on hardware so far: the [Xiegu G90](docs/radios/xiegu-g90.md) |
| **First modem** | [Pyrsos-DATAC](docs/profiles/pyrsos-datac.md), an open modem built on the codec2 data waveforms, with short bursts for calls and acknowledgements and a narrow signal of 300 Hz for bands such as 30 m. Its definition is registered as the first Pyrsos link profile. Two gateways exchange messages through it in simulation, and calls from a real radio were decoded by a receiver near its antenna. Not tested over a distance |
| **At the radio** | The gateway controls PTT and checks its release, pauses while the dial is elsewhere, and has Tune, Pause, Stop and Recover on its page. On the G90 with PTT by RTS, the radio returned to receive after a lost sound card, a pulled USB cable and a killed gateway. With PTT by CAT, a killed gateway left it transmitting until it was switched off: use RTS or DTR where the cable can |
| **Many stations** | Twelve busy stations on one calling frequency, each pair moving to a frequency of its own: 99.8% of the records are accepted on steady paths and 99.4% on fading ones, in simulation; without a move, 91.2% and 83.7% ([report](docs/reports/m7-many-stations.md)) |

**Next:** a message between two real radios. The [task
plan](docs/guide/pyrsos-guide-v1.0.md#8-task-plan) has the details, and the [decision
notes](docs/decisions/) the reasons.

> ⚠️ **Not field-tested yet.** No message has passed between two real radios. Until field testing is
> complete, use on the air is for testing, and no message should depend on it. Operators use it at
> their own responsibility.

## Documents

| | |
| --- | --- |
| [Protocol specification](docs/spec/pyrsos-spec-v1.0.md) | The normative description: frames, procedures, registries, the Pyrsos-IM profile |
| [Implementation guide](docs/guide/pyrsos-guide-v1.0.md) | How the reference implementation is built and tested, and the task plan |
| [Link profile Pyrsos-DATAC](docs/profiles/pyrsos-datac.md) | How frames travel over the first modem, registered as `0x0001` |
| [Golden vectors](vectors/pyrsos-v1-vectors.json) | Valid and invalid frames, to check any implementation byte for byte |
| [Decision notes](docs/decisions/) | Every decision taken while building, with its reasons |
| [Release notes](docs/releases/) | What each release contains, what was verified, and its known limits |

## Contributing

Bring a modem, an application or an independent implementation, or help with the reference
code (Python 3.12+, strictly typed, test-first). Changes visible on the air start as an
[enhancement proposal](docs/proposals/); everything else is a pull request. Every commit is
signed off under the Developer Certificate of Origin; there is no CLA. See
[CONTRIBUTING.md](CONTRIBUTING.md), and report security problems privately as
[SECURITY.md](SECURITY.md) describes.

The reference implementation is developed with AI assistance; the project maintainer makes the
technical decisions, reviews, approves and merges every change, and the CI gates check every
change before it is merged.

## Open by design

| | |
| --- | --- |
| Reference implementation | [GNU AGPL-3.0-or-later](LICENSE): whoever distributes Pyrsos, or runs a modified version as a network service, must offer the complete source under the same licence to the people who receive it or use it |
| The modem library, `native/modem` | [codec2](https://github.com/drowe67/codec2) by David Rowe and its contributors, under the [GNU LGPL 2.1](native/modem/codec2/COPYING), with changes for Pyrsos |
| The fonts of the web interface | [IBM Plex](https://github.com/IBM/plex) and [Source Serif 4](https://github.com/adobe-fonts/source-serif), under the [SIL Open Font License 1.1](src/pyrsos/gateway/ui/FONTS-LICENSE.txt) |
| Specification, registries, vectors | [CC BY-SA 4.0](LICENSE-SPEC): derived specifications stay open under the same terms |
| The protocol | [Open Protocol Pledge](PROTOCOL-PLEDGE.md): anyone may implement Pyrsos, in software or hardware, without fee or permission |

The project maintainer, currently SV1TEU, has final authority over enhancement proposals,
registry assignments and the Pyrsos name.

Pass the fire on. 73 de SV1TEU.
