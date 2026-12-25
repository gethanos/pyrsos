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
on. With the radio's sound card connected and the codec2 library installed
(`sudo apt install libcodec2-1.2` on Debian 13 and Ubuntu 24.04), setup turns the modem on too. Then
choose a band, and check the transmit level under **Status**: it starts very low. The modem has keyed one
radio and has not yet carried a message between two.
To sign in again later, or from another browser, make a sign-in token, with a name of your
choice:

```bash
cd ~/pyrsos && uv run python -m pyrsos.gateway.tokens ~/pyrsos-station.toml add laptop operator
```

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

Open the two addresses it prints, sign in with each token, press **Connect** and write. The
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
radio runs on Linux for now; Windows follows before the field tests. In the demo, `--loss 0.2`
makes the simulated band lose a fifth of all bursts, to watch retries at work; `--fresh` starts
with empty stores. [TESTING.md](TESTING.md) has things to try and how to report what you find.

## Where it stands

The latest release is [0.2.0](docs/releases/v0.2.0.md): Pyrsos now runs next to a real radio,
on Linux. That release has no modem and sends no messages over the air; `main` has the first one, as
below.

- **Works, in simulation:** the protocol's transport (sessions, reliable records, datagrams,
  flow control, recovery), Pyrsos-IM messaging between two gateways with a web interface and
  an API, and restarts on both sides without losing or duplicating a message.
- **Verified:** two independent codecs (Python and Rust) agree on every golden vector, and
  every night on 500,000 altered frames; every decoder is fuzzed every night; every session
  and record scenario passes thousands of simulated runs; the whole two-gateway path passes
  200.
- **With a real radio, on Linux; Windows follows before the field tests:**
  - Station setup in the browser ([decision 0094](docs/decisions/0094-station-setup-in-the-browser.md))
    or in a terminal: choose the radio, enter the callsign, press Set up. The gateway handles
    CAT, PTT and audio, tests the radio and starts the station.
  - 23 profiles for Icom, Yaesu, Kenwood, Xiegu and Elecraft radios; any other radio Hamlib
    supports can be chosen by hand.
  - The gateway keeps the radio's port to itself, controls PTT and checks its release, with a
    PTT test into a dummy load, a Tune button for the radio's own tuner, a Stop for users and operators and a Recover
    for operators.
  - Verified on hardware so far: the Xiegu G90, which was also set up in the browser. Verified
    radios are in [docs/radios](docs/radios/README.md); before connecting yours, read
    [TESTING.md](TESTING.md).
- **Works, in simulation, with many stations:** twelve stations calling on one frequency,
  and sessions moving off the calling frequency to frequencies of their own, tested against
  lost, repeated and late frames and against timing errors. With the moves, 98.3% of the
  records submitted are accepted, below the target of 99%; the
  [performance report](docs/reports/m6-performance.md) says where the rest are lost and what
  is still open. Senders pace themselves when they hear other stations, so heavy contention
  slows delivery instead of flooding the channel. With the times and collisions of the first modem,
  97.4% are accepted on steady paths and 95.4% on fading ones
  ([report](docs/reports/m7-many-stations.md)).
- **In progress, the first modem:** two open waveforms are chosen and measured on a simulated radio
  channel ([decision 0111](docs/decisions/0111-the-audio-channel-bench.md)), and the
  [link profile](docs/profiles/pyrsos-datac.md) that carries Pyrsos over them is written, as an
  experimental one. In simulation, two whole gateways exchange messages through the modem over
  fading channels, each delivered once across lost links and restarts, and each direction
  chooses its speed by what arrives
  ([decision 0117](docs/decisions/0117-the-same-tests-on-the-real-modem.md)). The gateway can run
  the modem on a sound card ([decision 0119](docs/decisions/0119-the-modem-on-sound-cards.md)): two
  gateways exchange messages in real time through virtual cards and emulated radios. The operator
  chooses the frequency, and Pyrsos pauses while the dial is elsewhere. A station can be paused, or its
  antenna tuned, during a session, which then goes on
  ([decision 0130](docs/decisions/0130-tune-pause-and-send-anyway.md)). Station setup turns the
  modem on; the operator chooses a band, and the gateway sets the radio's frequency and data mode and
  finds the receive level ([decision 0132](docs/decisions/0132-the-modem-in-station-setup.md)). Two stations in a session can
  move to another frequency together, and their radios return by themselves
  ([decision 0133](docs/decisions/0133-a-session-moves-a-real-radio.md)); this is off unless the
  operator turns it on. On a real station, a
  Xiegu G90 with a USB sound card, the modem listened, transmitted, and stopped in every fault that was
  tried ([results](docs/radios/xiegu-g90.md)). Nothing was decoded over the air yet.
- **Not yet:** messages over a real radio, and moving off the calling frequency on the air. Those are
  the next milestones, in the [implementation guide](docs/guide/pyrsos-guide-v1.0.md#8-task-plan).

> ⚠️ **Not on the air yet.** Pyrsos has not been tested over a radio link. Until field testing is
> complete, use on the air is for testing, and no message should depend on it. Operators use it at
> their own responsibility.

## Documents

| | |
| --- | --- |
| [Protocol specification](docs/spec/pyrsos-spec-v1.0.md) | The normative description: frames, procedures, registries, the Pyrsos-IM profile |
| [Implementation guide](docs/guide/pyrsos-guide-v1.0.md) | How the reference implementation is built and tested, and the task plan |
| [Link profile Pyrsos-DATAC](docs/profiles/pyrsos-datac.md) | How frames travel over the first modem; experimental |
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
