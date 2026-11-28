# Pyrsos 🔥

**An open HF data protocol and framework for connecting independent modems and applications. In development. By SV1TEU.**

Project homepage: [pyrsos.sv1teu.me](https://pyrsos.sv1teu.me)

Pyrsos is the shared layer between HF modems and the applications that use them.

## The name

Pyrsos (πυρσός) means signal torch. In 458 BC Aeschylus opened *Agamemnon* with a watchman waiting a full year for a fire on the horizon. When it came, it had crossed the Aegean hilltop by hilltop, from Ida to Argos: one message, relayed by people who trusted the next fire to be lit. Three centuries later Polybius described torches raised in two groups that spelled out letters across a valley.

Pyrsos takes the name and the idea: knowledge handed from station to station, and never owned by the one who lit it first.

## Why Pyrsos

Today an HF data application is usually built together with one specific modem. Discovery, sessions, reliable delivery and fragmentation are written again for each one, and the application runs only where that modem runs.

Pyrsos provides those parts once, as an open protocol stack between modems and applications:

```text
 Applications       built on Pyrsos by anyone; first example: Pyrsos-IM
 ─────────────────────────────────────────────────────────────────────
 Pyrsos transport   discovery · sessions · channels · reliable records    ← the core of Pyrsos
                    datagrams · flow control · recovery
 ─────────────────────────────────────────────────────────────────────
 Link profiles      openly documented waveforms, each modem connected
 and adapters       through an adapter
```

Pyrsos is the middle layer, together with the published contracts above and below it.

Pyrsos is independent by design:

- **Independent modems.** Any modem whose waveform is openly described can carry Pyrsos, and existing open modems are meant to join through adapters without changing. No single modem or waveform controls the network.
- **Independent implementations.** Anyone can implement Pyrsos from its public specification and prove it against the golden test vectors, without depending on the reference code.
- **Independent applications.** Applications are built on one common transport, so they are not tied to a particular modem. Modem developers can focus on the radio engineering, application developers on their applications.

A link profile describes a waveform completely, so anyone can build a modem for it. Stations that talk to each other use the same link profile; their modems may come from different developers, and everything above the link is shared.

## For operators

- **Offline first.** Everything works with no internet, no central server and no account. HF is often needed exactly when the internet is down.
- **Pyrsos-IM, the first application.** Messaging between stations, closer to a chat app than to a modem control panel. Each message goes from queued to sending, received and accepted; it counts as delivered only when the other station has saved it, and if it cannot be delivered, you are told.
- **Simple setup is a goal.** The Pyrsos gateway, the program that runs on the computer next to your radio, is meant to need only your radio model and its USB port, and to handle CAT, audio, PTT and modem configuration wherever the radio allows it.

## For developers

- **Implement the protocol** from the specification alone and check your implementation against the golden vectors, byte for byte.
- **Bring a modem**: describe its waveform as an open link profile, or write an adapter.
- **Bring an application**: define an application profile and use the transport's channels and records.
- **Contribute** to the reference implementation: Python 3.12+, strictly typed, test-first.

## Ideas waiting to be built

Pyrsos-IM is the first application, written alongside the reference implementation. Everything below is an open invitation: ideas, not promises, for anyone who wants to build them on Pyrsos.

**Applications**

- **File transfer:** larger files sent as reliable records, delivered whole or reported failed.
- **Store-and-forward mail and bulletins:** messages held by a station and passed on when the next path opens.
- **Relaying and mesh:** stations forwarding traffic for others, with bounded airtime.
- **Telemetry and weather:** sensor readings sent as datagrams, useless if late and never retransmitted.
- **Position reports:** where a portable or maritime station is, at a known interval.
- **Emergency net tools:** check-ins, structured forms and traffic lists for nets.
- **QSO confirmations:** contact confirmations exchanged directly over the air.

**Modems and link profiles**

- **Adapters for existing open modems:** connect a modem through its current interface, without changing the modem.
- **A weak-signal profile:** narrow, slow and hard to kill, for the worst conditions.
- **A fast profile:** quicker and wider, for when the band is open.
- **An embedded modem board:** a small box between radio and computer running a profile in firmware.
- **SDR implementations:** a published profile implemented directly in software-defined radio.
- **A Pyrsos-native modem:** a waveform designed with Pyrsos in mind, just another link profile with no special status.

## Status

Pyrsos is young. What exists today:

| Part | State |
| --- | --- |
| Protocol specification v1.0 | Revision 10: the wire format is a public interoperability freeze; changes go through enhancement proposals |
| Golden test vectors and independent generator | Done |
| Codec (milestone M1) | Done: every frame type, validation and anti-replay, with no failure in 100,000 fuzzed inputs per decoder |
| Second independent codec in Rust | Done: written from the specification, passes every golden vector, and agrees with the Python codec on every mutated frame tried; the wire format is frozen for interoperability |
| Adapter contract and simulator (M2) | Done: fake, loopback and simulated adapters, channel models, discrete-event simulator with captures, simulated transmit controller |
| Sessions (M3) | Done: session setup and recovery, beacons, presence, channel access, channels, liveness, DISCONNECT, ERROR and identification, run together by the station runtime; every session scenario passes over 2,000 seeds |
| Records and flow control (M4) | Done: reliable records with acknowledgement, the application path, credit flow control, cancel and expiry, datagrams, the scheduler and Pyrsos-SIM rate control; gate passed over 2,000 seeds |
| Pyrsos-IM and gateway (M5) | In progress: two gateways exchange Pyrsos-IM messages in simulation through a web interface, with retries across sessions by message UID, expiry and restarts on both sides; a station file read whole before anything opens, safe start-up with PTT released and verified, diagnosable logs, a REST API with bearer tokens, roles, idempotency keys and rate limits, and live events over WebSocket |
| Multi-station simulation and QSY (M6) | Planned |
| First real link profiles and RF trials (M7, M8) | Planned |

> ⚠️ **Not on the air yet.** Do not transmit with Pyrsos software until field testing and the regulatory review are complete.

## Try it: two stations on one computer

The demo runs two Pyrsos gateways, each with its own store and web interface, linked by the
simulator in real time. Nothing is transmitted and no radio is needed.

```bash
uv sync --extra gateway
uv run python -m pyrsos.demo
```

It prints two addresses and a sign-in token for each station. Open both in your browser, sign
in, connect one station to the other and send a message. `--loss 0.2` makes the simulated band
lose a fifth of all bursts, to watch retries at work; `--data DIR` chooses where the two stores
live, so a restart keeps the conversation.

## Documents

| Document | Path |
| --- | --- |
| Protocol specification (normative) | [`docs/spec/pyrsos-spec-v1.0.md`](docs/spec/pyrsos-spec-v1.0.md) |
| Implementation guide | [`docs/guide/pyrsos-guide-v1.0.md`](docs/guide/pyrsos-guide-v1.0.md) |
| Golden vectors | [`vectors/pyrsos-v1-vectors.json`](vectors/pyrsos-v1-vectors.json) |
| Decision notes | [`docs/decisions/`](docs/decisions/) |
| Profile registries | [`docs/registry/`](docs/registry/) |

## Development

```bash
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy src
uv run lint-imports
```

## Open by design

Amateur radio is about sharing knowledge. Pyrsos is built so that no developer, vendor or closed waveform can ever lock it away.

| What | Licence or rule |
| --- | --- |
| Reference implementation | [GNU AGPL-3.0-or-later](LICENSE): whoever distributes Pyrsos, or runs a modified version as a network service, must publish the complete source under the same licence |
| Specification, registries, vectors | [CC BY-SA 4.0](LICENSE-SPEC): derived specifications stay open under the same terms |
| The protocol | [Open Protocol Pledge](PROTOCOL-PLEDGE.md): anyone may implement Pyrsos without fee or permission |
| Contributions | Developer Certificate of Origin, no CLA: contributors keep the copyright in their contributions |

The project maintainer, currently SV1TEU, has final authority over enhancement proposals, registry assignments and the Pyrsos name. See [CONTRIBUTING.md](CONTRIBUTING.md) before your first pull request.

Pass the fire on. 73 de SV1TEU.
