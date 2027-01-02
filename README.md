<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Pyrsos 🔥

**An open protocol for data over amateur HF radio: messages, maps, forms and files, without the internet.**

[Website](https://pyrsos.sv1teu.me) · [The film](https://pyrsos.sv1teu.me/film/), ten minutes, in six languages · [Try it](#try-it) ·
[Build on it](#build-on-it) · [Where it stands](#where-it-stands)

In the play of Aeschylus, the news that Troy has fallen reaches Argos in one night, from one fire on a mountain to the next. A
*pyrsós* (πυρσός) was such a fire. HF radio still works that way: a signal goes from one station to another, over a sea or a continent,
with nothing in between that somebody else has to keep running.

Pyrsos brings data to it. It runs on your own computer, beside your radio, and you use it in the browser.

![The gateway's page: the band, a conversation with another station, and the stations heard](docs/images/gateway.png)

*Pyrsos-IM, the messaging. The stations and the radio in the pictures of this page are simulated.*

## What you can do with it

**Talk.** Write to a station, and see when it has your message. What you write before it can be reached waits, and goes out when the two of
you connect. A beacon now and then lets others see that you are there.

**Share one map.** Fires, closed roads, teams, shelters, water: every station marks what it knows, and all end with the same map. Only the
points go over the air, in a few seconds each. The map itself is on your computer, with its roads once you have got your
region.

![EmComm Map: a city with its roads, and points for a fire, a medical incident, a closed road, a team, supplies and a shelter](docs/images/emcomm-map.jpg)

*EmComm Map. © OpenStreetMap contributors*

<table>
<tr><th width="50%">Fill in a form</th><th width="50%">See who you hear</th></tr>
<tr>
<td><img src="docs/images/emcomm-forms.png" alt="EmComm Forms: a situation report with its place, time and description"></td>
<td><img src="docs/images/station-map.png" alt="The station map: Europe around our own station, with circles of distance, and a station heard in Germany"></td>
</tr>
<tr>
<td>Check-ins, situation reports, requests and answers, for emergency nets and exercises. Each station reads them in its own language.</td>
<td>How far, and in which direction. Find the locator of a town too.</td>
</tr>
</table>

**Send a file,** in pieces. What is lost goes again, and after an interruption it goes on from where it was. The other operator accepts it
first.

**All of it works without the internet,** and comes with Pyrsos in English, Greek and Spanish.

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

### macOS, on a Mac with an Apple chip

No station has run there with a radio yet. The app is in the [nightly build](https://github.com/gethanos/pyrsos/releases/tag/nightly),
and in no release so far.

1. Download the `.dmg` file, open it and drag **Pyrsos** to **Applications**.
2. Start it. macOS refuses it once: [how to allow it](TESTING.md#macos).
3. Choose your radio, enter your callsign and press **Set up**. Allow the microphone when macOS asks: it means your radio's sound card.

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

The demo runs two stations on your computer, and nothing is transmitted. It is **Pyrsos demo** in the menu, and on macOS
**Demo, without a radio** in the menu of the app. On other Linux systems:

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

## Build on it

Usually an HF data application is made for one modem, and everything between the two is written anew each time. Pyrsos is that part in the
middle, written once and open to everybody.

![Applications on top, such as Pyrsos-IM, EmComm Map and yours. Pyrsos in the middle finds the stations, opens the session, brings the data across and repeats what was lost. Below it the modems, Pyrsos-DATAC or yours, and then the HF radio](docs/images/layers.svg)

**Make an app.** It is one HTML file. You hand over some bytes, and they arrive at the other station: you need to know nothing of modems or
of keying a radio. Start from [an example of about fifty lines](docs/apps.md) and try it in the demo, without a radio.

**Bring a modem.** If its waveform is openly described, it can carry Pyrsos, and every app then works over it. This is what a [link
profile](docs/profiles/pyrsos-datac.md) looks like.

**Write it in another programming language.** The [specification](docs/spec/pyrsos-spec-v1.0.md) is open, and the [golden
vectors](vectors/pyrsos-v1-vectors.json) check every byte. A codec in Python and one in Rust already agree on all of them.

**Or bring only the idea:** bulletins, mail, a logbook, relaying over several stations, sensors far from any network. The
[discussions](https://github.com/gethanos/pyrsos/discussions) are the place for it.

## Where it stands

The latest release is [0.6.0](docs/releases/v0.6.0.md), experimental. The newest changes are in the [nightly
build](TESTING.md#the-nightly-build).

> ⚠️ **Field tests are under way.** Until they are complete, use on the air is for testing, and no message should depend on it.
> Operators use it at their own responsibility.

- **The protocol:** sessions, reliable records, datagrams, flow control and recovery work, tested over thousands of simulated runs.
- **The modem,** [Pyrsos-DATAC](docs/profiles/pyrsos-datac.md), is open and built on the codec2 data waveforms, with a narrow signal of
  300 Hz for bands such as 30 m. Two gateways exchange messages through it in simulation, and calls from a real radio were decoded by a
  receiver near its antenna.
- **Your radio:** 23 profiles to choose from, and any other radio that [Hamlib](https://hamlib.github.io/) supports, set by hand. Verified
  on hardware so far: the [Xiegu G90](docs/radios/xiegu-g90.md).
- **Keying:** the gateway controls PTT and checks that it was released. On the G90 with PTT by RTS, the radio returned to receive after a
  lost sound card, a pulled USB cable and a killed gateway. With PTT by CAT, a killed gateway left it transmitting until it was switched
  off: use RTS or DTR where the cable can.
- **A busy frequency:** with twelve busy stations, each pair moving to a frequency of its own, 99.8% of the records are accepted on steady
  paths and 99.4% on fading ones, in simulation ([report](docs/reports/m7-many-stations.md)).

**Next:** contacts between real stations, over real paths. The [task plan](docs/guide/pyrsos-guide-v1.0.md#8-task-plan) has the details,
and the [decision notes](docs/decisions/) the reasons.

## Documents

| | |
| --- | --- |
| [Protocol specification](docs/spec/pyrsos-spec-v1.0.md) | The normative description: frames, procedures, registries, the Pyrsos-IM profile |
| [Implementation guide](docs/guide/pyrsos-guide-v1.0.md) | How the reference implementation is built and tested, and the task plan |
| [Link profile Pyrsos-DATAC](docs/profiles/pyrsos-datac.md) | How frames travel over the first modem, registered as `0x0001` |
| [Write an app](docs/apps.md) | An application for the gateway in one HTML file, experimental. With an example to start from, and [more apps to try](apps/README.md) |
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
