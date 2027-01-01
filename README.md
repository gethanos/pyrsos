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

**On the air, use it for testing only, at low power at first, with an antenna or a dummy load connected.**

### Windows 10 or 11

1. Download the `.exe` file from the [latest release](https://github.com/gethanos/pyrsos/releases/latest) and run it.
2. Start **Pyrsos** from the Start menu. Its page opens in the browser.
3. Choose your radio, enter your callsign and press **Set up**.

### Debian, Ubuntu or Raspberry Pi OS

1. Download the `.deb` file from the [latest release](https://github.com/gethanos/pyrsos/releases/latest), `amd64` for a PC or `arm64` for a Raspberry
   Pi, and install it in its folder with `sudo apt install ./pyrsos_*.deb`.
2. Start **Pyrsos** from the menu of programs, or type `pyrsos` in a terminal and open the address it prints.
3. Choose your radio, enter your callsign and press **Set up**.

### Other Linux

1. Run this line in a terminal. It installs everything it needs, [Hamlib](https://hamlib.github.io/) too, and may ask for your
   password:

   ```bash
   curl -LsSf https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.sh | sh -s station
   ```

2. Open the address it prints.
3. Choose your radio, enter your callsign and press **Set up**.

The modem comes with Pyrsos. [TESTING.md](TESTING.md) has the first steps on the page, a contact between two stations,
and how to send what happened.

### Without a radio

The demo runs two stations on your computer, and nothing is transmitted. It is **Pyrsos demo** in the menu. On other
Linux systems and macOS:

```bash
curl -LsSf https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.sh | sh
```

### From the source

With git and [uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/gethanos/pyrsos.git && cd pyrsos
uv sync --extra gateway --extra modem
uv run python -m pyrsos.demo                              # the demo
uv run python -m pyrsos.gateway ~/pyrsos-station.toml     # a station with a real radio
```

## Where it stands

The latest release is [0.5.0](docs/releases/v0.5.0.md), experimental: a station beside a real radio, on Windows and on Linux, with apps on its page. For the
newest changes there is a [nightly build](TESTING.md#the-nightly-build).

| | |
| --- | --- |
| **Protocol** | Sessions, reliable records, datagrams, flow control and recovery work, tested over thousands of simulated runs. Two independent codecs, in Python and Rust, agree on every golden vector |
| **Pyrsos-IM** | Messaging between two gateways, with a web interface in English, Greek and Spanish and an API. The operator answers calls, or lets the station do it, and can let it send a beacon now and then, so that others see it is there. Each message is stored once, across lost links and restarts |
| **Apps** | An app is one HTML file, in a frame of the gateway's page, that exchanges data with the same app at another station. A map of the stations heard comes with the gateway, and from the release after 0.5.0 also File Transfer and, for emergency nets and exercises, EmComm Forms and EmComm Map, a map that stations keep together, with roads once the gateway has got a map of the region. [Write your own](docs/apps.md) |
| **Station setup** | In the browser or a terminal, on Linux and on Windows: choose the radio, enter the callsign, press **Set up**. 23 radio profiles, and any other radio Hamlib supports by hand. Verified on hardware so far: the [Xiegu G90](docs/radios/xiegu-g90.md) |
| **First modem** | [Pyrsos-DATAC](docs/profiles/pyrsos-datac.md), an open modem built on the codec2 data waveforms, with short bursts for calls and acknowledgements and a narrow signal of 300 Hz for bands such as 30 m. Its definition is registered as the first Pyrsos link profile. Two gateways exchange messages through it in simulation, and calls from a real radio were decoded by a receiver near its antenna. Its field tests are under way |
| **At the radio** | The gateway controls PTT and checks its release, pauses while the dial is elsewhere, and has Tune, Pause, Stop and Recover on its page. On the G90 with PTT by RTS, the radio returned to receive after a lost sound card, a pulled USB cable and a killed gateway. With PTT by CAT, a killed gateway left it transmitting until it was switched off: use RTS or DTR where the cable can |
| **Many stations** | Twelve busy stations on one calling frequency, each pair moving to a frequency of its own: 99.8% of the records are accepted on steady paths and 99.4% on fading ones, in simulation; without a move, 91.2% and 83.7% ([report](docs/reports/m7-many-stations.md)) |

**Next:** contacts between real stations, over real paths. The [task
plan](docs/guide/pyrsos-guide-v1.0.md#8-task-plan) has the details, and the [decision
notes](docs/decisions/) the reasons.

> ⚠️ **Field tests are under way.** Until they are complete, use on the air is for testing, and no
> message should depend on it. Operators use it at their own responsibility.

## Documents

| | |
| --- | --- |
| [Protocol specification](docs/spec/pyrsos-spec-v1.0.md) | The normative description: frames, procedures, registries, the Pyrsos-IM profile |
| [Implementation guide](docs/guide/pyrsos-guide-v1.0.md) | How the reference implementation is built and tested, and the task plan |
| [Link profile Pyrsos-DATAC](docs/profiles/pyrsos-datac.md) | How frames travel over the first modem, registered as `0x0001` |
| [Write an app](docs/apps.md) | An application for the gateway in one HTML file, experimental. With an example to start from, and [apps to try](apps/README.md) |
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
