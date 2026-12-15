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

![Pyrsos-IM, the first application on Pyrsos, in the simulation demo: two stations exchanging messages](docs/images/demo.png)

*Pyrsos-IM, the first application built on Pyrsos, in the simulation demo. Nothing is transmitted.*

## Try it: two stations on one computer

The demo runs Pyrsos-IM, the first application on Pyrsos, on two gateways, DEMO1 and DEMO2, each with its own store and web interface,
linked by the simulator. Nothing is transmitted and no radio is needed.

One line sets it up and starts it. On Linux or macOS, in a terminal:

```bash
curl -LsSf https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.sh | sh
```

On Windows, in PowerShell:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.ps1 | iex"
```

It installs [uv](https://docs.astral.sh/uv/) if it is missing (on Windows also git, with
winget), clones Pyrsos into `pyrsos` in your home directory, installs it and starts the demo.
Run the same line again to update. On Linux it needs git, which it asks you to install if it is
missing. To read a script before running it, open its address in a browser:
[try.sh](tools/try.sh), [try.ps1](tools/try.ps1).

### Step by step

You need git, [uv](https://docs.astral.sh/uv/) and Python 3.12 or later, which uv downloads if it is missing.

```bash
git clone https://github.com/gethanos/pyrsos.git && cd pyrsos
uv sync --extra gateway
uv run python -m pyrsos.demo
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

The demo is checked on Linux and Windows in CI and should run on macOS. Using Pyrsos with a real
radio isn't finished yet; it will be supported on Linux first, then on Windows before the field tests, and it needs
[Hamlib](https://hamlib.github.io/) installed from your distribution.

Open the two addresses it prints, sign in with each token, press **Connect** and write. The
interface's **Help** explains the rest. `--loss 0.2` makes the simulated band lose a fifth of
all bursts, to watch retries at work; `--fresh` starts with empty stores. [TESTING.md](TESTING.md) has
things to try and how to report what you find.

## Where it stands

The latest release is [0.1.1](docs/releases/v0.1.1.md), still for simulation only: fixes from
review and testing over the first public test release, 0.1.0, with nothing changed on the air.

- **Works, in simulation:** the protocol's transport (sessions, reliable records, datagrams,
  flow control, recovery), Pyrsos-IM messaging between two gateways with a web interface and
  an API, and restarts on both sides without losing or duplicating a message.
- **Verified:** two independent codecs (Python and Rust) agree on every golden vector, and
  every night on 500,000 altered frames; every decoder is fuzzed every night; every session
  and record scenario passes thousands of simulated runs; the whole two-gateway path passes
  200.
- **In progress on `main`:** station setup for real radios on Linux, in the browser or in a
  terminal, which finds the radio on USB, offers every model the installed Hamlib supports, with profiles for common
  Icom, Yaesu, Kenwood, Xiegu and Elecraft radios, tests the connection and writes the station
  file; a PTT test into a dummy load; and the gateway running next to a real radio, which
  watches it, verifies PTT and starts the radio's built-in tuner on the operator's request,
  without a modem yet, tested on a Xiegu G90 into a dummy load.
  Pyrsos does not yet send messages over a real radio. Opening a radio's serial port during
  setup can still key some interfaces for a moment; see [TESTING.md](TESTING.md), which also
  has the procedure for verifying your own radio. Verified radios and their results are in
  [docs/radios](docs/radios/README.md).
  Setup in the browser ([decision 0094](docs/decisions/0094-station-setup-in-the-browser.md))
  is tested against an emulated radio, not yet on a real station.
- **Not yet:** messages over a real radio, real modems, crowded bands with many stations, and moving off
  the calling frequency. Those are the next milestones, in the
  [implementation guide](docs/guide/pyrsos-guide-v1.0.md#8-task-plan).

> ⚠️ **Not on the air yet.** Do not transmit with Pyrsos software until field testing and the
> regulatory review are complete.

## Documents

| | |
| --- | --- |
| [Protocol specification](docs/spec/pyrsos-spec-v1.0.md) | The normative description: frames, procedures, registries, the Pyrsos-IM profile |
| [Implementation guide](docs/guide/pyrsos-guide-v1.0.md) | How the reference implementation is built and tested, and the task plan |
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
| Specification, registries, vectors | [CC BY-SA 4.0](LICENSE-SPEC): derived specifications stay open under the same terms |
| The protocol | [Open Protocol Pledge](PROTOCOL-PLEDGE.md): anyone may implement Pyrsos, in software or hardware, without fee or permission |

The project maintainer, currently SV1TEU, has final authority over enhancement proposals,
registry assignments and the Pyrsos name.

Pass the fire on. 73 de SV1TEU.
