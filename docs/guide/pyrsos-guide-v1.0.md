<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Pyrsos Implementation Guide v1.0

2026-11-17 · SV1TEU (Athanasios Antonios Georgalas)

This guide turns the Pyrsos Protocol Specification v1.0 (`docs/spec/pyrsos-spec-v1.0.md`; its first line names the current revision) into a build plan: the stack, the interfaces in code, the tests, and a numbered task list that we work through one task per session. The specification decides what goes on the wire; this guide decides how the reference implementation is built.

## 1. How to use these documents

| Document | Role | Changes through |
| --- | --- | --- |
| Pyrsos Protocol Specification v1.0 (`docs/spec/pyrsos-spec-v1.0.md`) | Normative: wire format, procedures, conformance | Enhancement proposals (spec 15.3, `docs/proposals/`) |
| This Implementation Guide (`docs/guide/pyrsos-guide-v1.0.md`) | Normative for the reference implementation only: stack, interfaces, layout, tasks | Normal pull requests |
| `vectors/pyrsos-v1-vectors.json` and `generate_vectors.py` | Normative test data; the file wins over any excerpt | Same change as the spec rule it tests |

When the guide and the specification disagree on anything observable on the air, the specification wins and the guide is fixed.

The Markdown files in the repository are the authoritative copies of both documents; earlier drafts kept elsewhere are historical (decision 0002).

**Design goal: one-time station setup.** An operator configures the station once, in the gateway, and every Pyrsos application uses it. Choosing the radio model and its USB port is enough for radios with built-in USB; nobody should need to understand Hamlib, `rigctld`, serial parameters, PTT interfaces, audio devices or modem settings to start (section 4.1).

### 1.1 How we build together

- **Repository.** `github.com/gethanos/pyrsos`, public from the first test release; default branch `main`, protected; every change through a pull request with green CI.
- **One task per session.** Each working session names one task ID from section 8 (for example `T1.3`). Development is AI-assisted: each proposed patch series (`git format-patch`) is prepared with its tests and a short summary; the project maintainer makes the technical decisions, reviews, approves, signs off (DCO) and merges each change, and the CI gates check every change before it is merged.
- **Definition of done** for every task: code, type-checked, tests for every rule touched (with conformance IDs), vectors pass, CI green, docs updated if an interface changed.
- **Spec questions found while coding** are never resolved silently in code. The decision is recorded in a short note in `docs/decisions/` within the same patch, and the specification is updated to match. A note is a record: a later change adds a correction marker, it never rewrites the note.
- **Order is fixed by section 8.** Later tasks may not start before the gate of the milestone they depend on is green.

## 2. Technology stack

The reference implementation is Python 3.12+ on asyncio with almost no runtime dependencies in the protocol core, because the core must be readable by any amateur, testable without hardware, and portable to a Raspberry Pi; speed-critical DSP lives in the modems, not in Pyrsos.

| Area | Decision | Why |
| --- | --- | --- |
| Language | Python 3.12+ | Readable reference for the community; HF data rates are bytes per second, so performance is not a constraint |
| Second codec (M0 gate) | Rust crate `pyrsos-codec` | Proves the spec is implementable independently; later usable on embedded hardware |
| Concurrency | asyncio for I/O only; state machines synchronous and pure | Serial, socket and HTTP libraries all support asyncio; pure machines are trivially testable |
| Core dependencies | Standard library only | Easy audit, easy install, no supply-chain surprises in the protocol path |
| Data models | Frozen `dataclasses` with `slots=True`; `enum.IntEnum` for registries | Immutable frames, exact field names from the spec |
| CRC-32C | Pure-Python table-driven in core; optional `crc32c` package used when installed | Both paths tested against the vectors |
| Packaging and tooling | `uv`, `pyproject.toml` (hatchling), `ruff` (lint and format), `mypy --strict` | Fast, reproducible, one config file |
| Tests | `pytest`, `hypothesis` for properties and structured fuzzing, coverage | Property tests find the edge cases HF will hit |
| Persistence | `sqlite3` (stdlib), WAL mode, `synchronous=FULL` for the Pyrsos-IM inbox, numbered SQL migrations | Durable acceptance needs real fsync; no ORM in the delivery path |
| Gateway API | FastAPI + uvicorn, REST + WebSocket, bearer tokens with roles | Mature, typed, documented OpenAPI for third-party clients |
| Radio control | Hamlib `rigctld` over TCP; serial RTS/DTR PTT via `pyserial` as alternative; VOX not supported | rigctld isolates rig-driver crashes from the gateway; VOX cannot be verified, so it cannot be safe |
| Configuration | TOML (`tomllib`), one file per station, validated at start | Human-editable, stdlib |
| Logging and capture | stdlib `logging` with JSON output; frame capture as JSON Lines (`.pyrcap`) with timestamps, direction and hex | Captures replay into the simulator to reproduce field bugs |
| Simulator | Pure-Python discrete-event, seeded `random.Random` per run | Deterministic, no NumPy in the core |
| Modem audio | A library of codec2's data modes, built from `native/modem` and shipped in the package, through `ctypes`; NumPy (extra `modem`) for the audio channel bench | An open modem, the same on every computer, that needs no compiler and no package of the distribution (decisions 0110, 0135); the protocol core needs neither |
| Sound cards | ALSA's library through `ctypes`, the card opened itself; NumPy (extra `modem`) between its rate and the modem's | The card's position and its errors directly, and no sound server that moves the sound to another card (decision 0119); on Windows WASAPI in exclusive mode, for the same reasons (decision 0154), and on macOS CoreAudio, with what plays taken for the gateway alone (decision 0183) |
| Web UI (M5) | Static HTML/JS served by the gateway, no build step | Low maintenance; third parties can build better clients on the API |
| CI | GitHub Actions: lint, types, tests on Python 3.12 and 3.13, vectors, coverage gate | Public, free for open source |
| Platforms | The gateway on a real radio: Linux x86\_64 and arm64 (Raspberry Pi 4/5) first, then Windows, before the M8 field tests (decision 0095); macOS on Apple chips, not checked with a radio (decisions 0182 to 0184). The simulation demo: checked in CI on Linux, Windows and macOS (gate 11) | Where shacks and gateways actually run; testers use what they have |

## 3. Lessons applied from other systems

Pyrsos borrows proven mechanisms and avoids known failure patterns; nothing below is copied code, only design lessons. Each row names the Pyrsos rule that carries the lesson, so a reviewer can check it was applied.

| Source | Lesson | Where Pyrsos applies it |
| --- | --- | --- |
| AX.25 | The Poll/Final bit hands the channel over cleanly on half-duplex | POLL flag (spec 5.3) |
| AX.25 | Receiver Not Ready stops a sender without tearing down the link | Credit 0 (spec 7.7) |
| AX.25 | Selective reject beats go-back-N when every retransmission costs seconds | Selective record ACK bitmaps (spec 7.4) |
| AX.25 on HF | A link protocol without strong FEC collapses on fading HF | All error correction belongs to the link profile; Pyrsos adds only CRC |
| KISS | A thin host/modem boundary lets protocols outlive modems | Adapter contract (spec 3.5) |
| KISS | No flow control and no transmit status cause silent drops and blind timers | Job lifecycle, backpressure and cancel in the adapter |
| ARDOP | Control frames must be robust whatever the data mode | Robust mode (spec 11.2) |
| ARDOP | The receiver's quality reports drive speed changes | Receiver-driven rate (spec 11.5, Appendix A.5) |
| ARDOP | Listen before transmitting and use a busy detector | Channel access (spec 6.2), transmit controller |
| VARA | A capable, widely used modem shows what careful HF engineering delivers; because it is closed, the applications built on it follow one developer's decisions | Open adapter API, an independently implementable specification and golden vectors (spec 3.5, 14) |
| VARA | Licence terms set by one party decide who may use, redistribute or build on it | Copyleft, open registry rule, Open Protocol Pledge (spec 15.3) |
| PACTOR | Memory ARQ (combining repeated copies) is a large gain on fading channels | Combining stays inside the modem; the link layer's own retries repeat byte-identical frames so a modem can combine them, and each link profile declares whether it does (spec 11.7). Pyrsos's own retransmissions are new frames |
| Winlink B2F | Stable message IDs prevent duplicates across reconnects | Pyrsos-IM 64-bit UID and duplicate store (spec 10) |
| Reticulum | A generic resource transfer frees applications from reliability code | Reliable records (spec 7) |
| Reticulum | Built-in encryption can make a protocol unsuitable in some amateur-radio contexts, depending on national rules | The transport defines no encryption and does not examine an application's data (spec 13.1) |
| TCP | Head-of-line blocking stalls unrelated data | Sequence numbers are anti-replay only (spec 4.4) |
| TCP | Adaptive retransmission timers with Karn's rule (never time a retransmitted unit) | Record ACK timeout estimator (section 6.7 of this guide, Appendix A.4) |
| QUIC | Connection IDs, ACK ranges, and never reusing a packet number | Session ID, aggregated ACKs, new sequence for every new frame |
| IPsec / DTLS | Sliding anti-replay bitmap | Spec 4.4, vectors W-001 and W-WRAP-001 |
| FT8 / JS8Call | Shared calling frequencies saturate quickly with automatic traffic | Airtime-budgeted beacons, any-frame presence (spec 6.2) |
| FT8 | Depending on accurate UTC excludes stations without time sync | No Pyrsos function requires UTC |
| APRS digipeating | Unbounded relaying floods a channel | No relaying in v1; every retry and timer bounded |

## 4. Real RF problems and how the code handles them

Most field failures of HF data systems come from the station, not the protocol: PTT, audio levels, RF in the shack, clocks. The gateway treats each as an expected event with a defined response. The last column says how the handling is verified, because a mechanism in the code, a simulated fault and a protected real station are different claims:

- **Unit:** a software transition or calculation, tested in isolation.
- **Sim:** behaviour under a fault the simulator injects (named in brackets).
- **HIL:** hardware in the loop, a real radio and adapter into a dummy load.
- **RF:** a field test over a real radio path (M8).

| Problem in the field | Symptom | Handling in Pyrsos code | Verified by |
| --- | --- | --- | --- |
| PTT latency and T/R relay time | First part of a burst lost; peer answers into own TX | PTT latency and turnaround guard from the link profile and the radio profile, applied before every transmission in both directions; nothing sent before the guard ends | Sim (PTT latency, turnaround); HIL |
| Stuck PTT (software crash, RF on the CAT cable) | Carrier for minutes | Layered release paths, below; state readback via `rigctld` | Unit; Sim (adapter crash mid-burst); HIL (process kill and USB unplug while keyed) |
| RF feedback into USB, serial or audio | CAT drops, USB resets, garbled decodes while transmitting | Radio and adapter health monitored before and during every transmission; any loss of radio control or adapter health aborts the transmission and releases PTT; transmission inhibited until recovery is verified (spec 13.3) | Sim (radio disconnect during TX); HIL |
| ALC overdrive | Splatter, wide signal, poor decodes at the peer | Operator setup, not protocol: the transmit level starts low, and a guided check (4.1) finds the level below the radio's limit from what its power meter shows (decisions 0132, 0134). Low peer SNR alone does not indicate ALC problems | HIL (calibration); RF |
| AGC recovery after own transmission | Missed start of the peer's reply | Turnaround guard includes AGC recovery; the value comes from the radio profile, because it varies by radio and settings | Sim (turnaround); RF |
| Sound-card sample-rate offset and drift | Timing drift, decode failures on long bursts | Modem responsibility; adapter reports decode failures and timing uncertainty | Sim (timestamp error); RF |
| Frequency offset and drift | Decode failures | Modem responsibility; each link profile states its offset tolerance and the adapter reports decode failures when it is exceeded | Watterson channel simulation (M7); RF |
| QSB fades of seconds to minutes | Burst losses in clusters | Record ARQ with backoff, recovery budget; Gilbert-Elliott parameters chosen to give fade lengths of seconds to minutes | Sim (burst loss); Watterson (M7); RF |
| QRM and impulsive noise | Random frame losses, false busy | Advisory channel assessment; busy deferral bounded at the maximum deferral, then a failed try the operator can see (spec 6.2); never blind retransmission | Sim (independent loss, busy false positives) |
| Asymmetric paths (power, antennas, local noise) | One side hears, the other does not | Receiver-driven rate per direction; initiator-driven recovery | Sim (asymmetric loss) |
| Hidden terminals | Collisions with stations the sender cannot hear | Randomized backoff and short bursts reduce collisions but cannot prevent them; no channel reservation is claimed | Sim (multi-station hidden terminals) |
| Long and variable delays | Premature timeouts | Adaptive ACK timeout with Karn's rule and capped exponential backoff, bounded 3 to 60 s (6.7); fragment retries bounded (spec 7.6) | Unit (ACK timer); Sim (delay distribution) |
| Gateway or power restart | Lost session state, possible stuck PTT | PTT released and verified unkeyed at start-up; discovery silence for the idle limit (spec 4.4); sessions not resumed; IM resends by UID | Sim (gateway restart); HIL |
| Duty cycle and transmitter heating | Power fold-back, failures on long transfers | Maximum continuous key-down from the link profile and cumulative airtime per rolling window (default 10 minutes, fraction per radio profile); every transmission counts, control and retries included (spec 13.3) | Unit (airtime accounting); HIL |
| Unattended automatic operation | Regulatory exposure | Operator authorization per channel profile; beacons and auto-accept disabled by default. Compliance stays the operator's responsibility | Unit (configuration) |

**PTT release paths.** No single mechanism can unkey a radio after every failure, so the gateway layers them, from normal to last resort:

1. **Transmit controller watchdog.** Ends every transmission at its planned airtime or the maximum key-down, whichever comes first, and verifies PTT off through readback. A tune of the radio's built-in tuner is the exception: the radio ends it, and one still keyed at the maximum key-down inhibits transmission until PTT reads back released (decision 0090).
2. **Emergency release.** On any adapter, `rigctld` or USB fault, the controller drops PTT by the most direct path it has: an unkey command, or dropping the serial RTS/DTR line.
3. **Fail-safe PTT line.** PTT on a serial RTS/DTR line drops by itself when the gateway process dies, because the gateway owns the port with `HUPCL` set and the operating system lowers the line when it closes the port; PTT keyed by a CAT command does not. Hamlib clears `HUPCL` on the ports it opens, which is why the gateway, not `rigctld`, owns the radio's port (decision 0087). Station setup (4.1) therefore prefers a hardware PTT line where the station has one, and says so where it has not.
4. **The radio's own transmit time-out timer.** The last line of defence, independent of any software; the setup checklist asks the operator to enable it.
5. **Start-up verification.** After any restart the gateway confirms the radio is unkeyed before it enables transmission.

Software can still hang in ways it cannot detect itself; layers 3 and 4 exist for that case.

### 4.1 Station setup (gateway)

The specification defines the protocol; the reference gateway is the station platform around it: radio and tuner control, the transmit controller, the store and the API. Someone may implement the protocol without adopting this gateway (decision 0015).

Radio configuration belongs to the gateway, never to an application. Applications reference the station radio and see its state (connected, healthy, busy, transmitting); they never open a serial port, key the radio or ask to transmit, because only the transmit controller decides what goes on air (spec 13.2, 13.3).

| Part | Responsibility |
| --- | --- |
| Radio profiles | Data files shipped with the gateway, not a specification registry, because radios do not affect interoperability. Each profile is a thin layer over Hamlib: Hamlib model, USB identifiers for detection, recommended PTT method, the CAT rate to set on the radio, audio device hints, turnaround and AGC allowances, duty-cycle fraction, level settings, a per-model menu checklist, and who verified it on real hardware: who ran the radio-side procedure in TESTING.md on it, with the results recorded in `docs/radios/`; turnaround and duty cycle stay defaults until measured with a modem |
| Device discovery | Lists serial and audio devices by stable identity (`/dev/serial/by-id`, on Windows the instance ID; USB vendor, product and serial number), never by names like `/dev/ttyUSB0` or `COM5`; pairs a radio's USB sound card with its serial port through their position in the USB tree. Detection only suggests a model: the gateway connects, the radio identifies itself through Hamlib, and the operator confirms. Where the platform can renumber a device (Windows after a USB reset or re-plug), the station file keeps each device's name next to its identifier; if the identifier is gone, the device with that exact name is used only when exactly one has it, never a guess between two |
| Station configuration | One declarative file owned by the gateway: radio, PTT method, audio devices, modem and limits; what the operator sets while the station runs, such as its frequency and the sound levels, is in the store beside it. Applications hold no CAT or audio settings |
| Antenna tuner | The radio's own, where Hamlib can start it over the `rigctld` link, unless the station file says none; external tuners come later. The operator starts it, with the Tune button beside the band or through the API (decision 0134), on the frequency the operator names, under the transmit controller like any transmission (spec 13.2, 13.3); the radio ends its tune, and PTT read back released completes it. During a session it waits for the burst under way, and the session goes on after it (decision 0130). Automatic tuning on a new frequency is not offered (decision 0090) |
| Hardware adapters | Radio and tuner control sit behind gateway hardware adapters, separate from modem adapters: a modem never knows a tuner exists. v1 ships the `rigctld` adapter; external tuners, rotators and antenna switches can be added later without touching the transport |
| Connection manager | Owns the radio's serial port, with its lines low from the moment it opens, and relays it to `rigctld` through a pseudo-terminal (decision 0087), on Windows through a TCP address of the same computer (decision 0153), on macOS as on Linux (decision 0182); reads the radio's frequency at an interval while nothing transmits, drops PTT through the transmit controller the moment the radio stops answering or its port is lost, and reopens the radio by its stable path only to recover, transmission coming back only after PTT reads back released (decision 0089). With a modem it also follows the dial: the operator chooses the frequency Pyrsos works on, any frequency, and while the dial is elsewhere the station is paused, which is neither a fault nor an inhibit (decision 0119). Reports `radio.*` events |
| Setup wizard | Choose the radio model and its USB port, then: connection test, PTT test into a dummy load, and the model's checklist (radio menu settings, enabling the transmit time-out timer). The modem goes on the radio's sound card without a question, and the operator then chooses a band in Pyrsos-IM, which sets the radio's dial and data mode. There the running station finds the receive level. The transmit level starts low, and the operator checks it with test bursts of the modem (decisions 0132, 0134). Setup runs in the browser, from a gateway started without a station file in setup mode, reachable only from the station itself and claimed with a one-time code, or in the terminal wizard, for headless stations, SSH sessions and scripts; both are front ends on one setup module and ask the same steps (decision 0094) |
| API | Extends `/api/v1/radio` with discovered devices and radio profiles, operator-only; in setup mode, `/api/v1/setup` claims the first operator token, runs the connection and PTT tests and saves the station file (decision 0094) |

Radios without built-in USB audio need an external interface; their serial and audio devices are separate, and the wizard asks for both. Modem audio settings for real link profiles (M7) reuse the same discovery. It works on Linux, Windows (decision 0152) and macOS (decisions 0182, 0183).

## 5. Repository layout and conventions

One repository holds the specification sources, vectors, Python packages and tests; dependencies between packages point only downward, and an import-linter check in CI enforces it.

```text
pyrsos/
  LICENSE                  AGPL-3.0-or-later (code)
  LICENSE-SPEC             CC BY-SA 4.0 (spec, registries, vectors)
  PROTOCOL-PLEDGE.md
  CONTRIBUTING.md          DCO sign-off, enhancement proposals, task workflow
  README.md
  pyproject.toml
  docs/
    spec/                  pyrsos-spec-v1.0.md, one file per spec version; revisions in its 16.4 and git
    guide/                 pyrsos-guide-v1.0.md, this guide
    decisions/             short decision notes made while coding
    registry/              link-profiles.toml, app-profiles.toml
    profiles/              link profiles defined outside the specification
  vectors/
    generate_vectors.py    independent generator (never imports pyrsos)
    pyrsos-v1-vectors.json
    generate_datac_vectors.py   the same for the first link profile
    pyrsos-datac-vectors.json   blocks of the first link profile
  src/pyrsos/
    codec/                 constants, registry, clock, interface; then crc32c, callsign, envelopes, frames, tlv
    state/                 pure machines: session, channel, records, qsy, timers
    transport/             runtime wiring: anti-replay, scheduler, flow control
    link_api/              adapter protocol, job lifecycle, metrics, profiles
    adapters/              fake/, loopback/, sim/ (Pyrsos-SIM), datac/ (codec2 modems), ardop/ (tests only)
    apps/im/               Pyrsos-IM codec, inbox, duplicate store
    gateway/               config, api/, auth, store/, ui/ (web interface), radio/, txcontrol/
    sim/                   channel models, audio channel bench, scenarios, runner, pyrcap replay
    demo/                  simulated stations joining sim and gateway; the two-station demo
  tests/
    conformance/           one test per catalogue ID (C01, R04, ...)
    unit/  property/  sim/
  native/modem/             the modem library: codec2's sources, Pyrsos' changes, the build (decision 0135)
  native/sound/             the part of the sound on macOS that is in C (decision 0183)
  rust/pyrsos-codec/        second independent codec (M0 gate)
```

**Allowed dependencies:** `demo` may use everything; nothing imports it. `codec` depends on nothing. `state` on `codec`. `transport` on `state`, `codec`, `link_api`. `apps` on the transport application API only. `gateway` and `sim` may use everything below them, but not each other. `adapters` on `link_api` only.

### 5.1 Conventions

- Every source file starts with `# SPDX-License-Identifier: AGPL-3.0-or-later`; vector and spec files use `CC-BY-SA-4.0`.
- Names follow the specification: `RecordAck`, `record_id`, `FrameType.RECORD_ACK`, reason codes as `IntEnum` members with the spec's numbers.
- Every rule implemented carries a reference comment to its spec section, for example `# spec 7.4: never clear a held bit`.
- Type hints everywhere; `mypy --strict` clean; no `Any` in `codec`, `state` or `transport`.
- Time is never read directly: no `time.time()`, `time.monotonic()` or `datetime.now()` outside `gateway/clock.py` and `sim/clock.py` (enforced by a ruff rule).
- Magic numbers live in `pyrsos/codec/constants.py` or the profile definition, never inline.
- Commits: Conventional Commits style (`feat(codec): ...`), each with `Signed-off-by` (DCO).
- Package version follows SemVer and is independent of the wire version byte.

### 5.2 Errors

- **Codec** raises `DecodeError(rule, action, error_code)` (section 6.2), where `rule` is the spec reference (for example `"5.4/8"`), `action` says whether to discard silently or discard and send ERROR, and `error_code` is the spec 5.9 code for ERROR. Callers never inspect messages.
- **State machines** never raise for protocol input. Invalid input is an event that produces actions (discard, send ERROR) and is counted in metrics. Exceptions inside a machine are bugs.
- **Adapters** never raise into the transport; failures become lifecycle and health events.
- **Gateway** maps internal failures to API problem responses (RFC 9457) and never to a transmission.

## 6. Core interfaces

These signatures are the contracts between packages; they pass `mypy --strict` as written and went into `src/pyrsos/` unchanged in task T1.1. Implementations may add private helpers but may not change a public signature without updating this section.

Where they live: 6.1 in `codec/clock.py`, 6.2 in `codec/interface.py`, 6.3 in `state/interface.py`, 6.4 in `link_api/interface.py`, 6.5 in `transport/api.py`, 6.6 in `gateway/txcontrol/interface.py` 6.7 in `transport/acktimer.py` and 6.8 in `transport/antireplay.py`; each package re-exports its public names. Wire constants are in `codec/constants.py` and the spec registries (frame types, capabilities, TLV types, reason and status codes, profile IDs) are `IntEnum`s in `codec/registry.py`. `ProfileRef` is defined in `codec/interface.py`, because frames carry profiles, and re-exported by `link_api` and by `transport/api.py`, so applications never import `link_api` or `codec` (decisions 0003, 0009).

### 6.1 Clock (`pyrsos/codec/clock.py`)

```python
class Clock(Protocol):
    def monotonic_ms(self) -> int: ...
    def utc_s(self) -> int | None:
        """Unix seconds, or None when no synchronized time source exists."""
```

### 6.2 Codec (`pyrsos/codec/`)

```python
@dataclass(frozen=True, slots=True)
class DiscoveryHeader:
    type: int
    sequence: int
    source: str
    destination: str | None  # None = broadcast


@dataclass(frozen=True, slots=True)
class SessionHeader:
    type: int
    session_id: int
    sequence: int
    dir_responder: bool  # flags bit 0
    poll: bool  # flags bit 1


Header: TypeAlias = DiscoveryHeader | SessionHeader


@dataclass(frozen=True, slots=True)
class ProfileRef:
    """A link or application profile: 16-bit ID and 8-bit version (spec 5.8)."""

    profile_id: int
    version: int


@dataclass(frozen=True, slots=True)
class Frame:
    header: Header
    body: Body  # union of the frame body dataclasses in frames.py


class DecodeAction(enum.Enum):
    DISCARD = "discard"  # silent
    ERROR = "error"  # discard and send ERROR (spec 8.6)


class DecodeError(Exception):
    def __init__(self, rule: str, action: DecodeAction, error_code: int | None = None) -> None:
        super().__init__(rule)
        self.rule = rule  # spec reference, e.g. "5.4/8"
        self.action = action
        self.error_code = error_code


@dataclass(frozen=True, slots=True)
class DecodeContext:
    mtu: int
    discovery_max: int


class Codec(Protocol):
    def encode(self, frame: Frame) -> bytes: ...
    def decode(self, data: bytes, ctx: DecodeContext) -> Frame:
        """Steps 1-6 and 8 of spec 5.4; raises DecodeError. Checks that need
        session or station state belong to the transport: negotiation (step 4),
        destination, Session ID lookup and DIR (step 6), anti-replay (step 7)."""
```

Each frame body is its own frozen dataclass named after the frame type (`Beacon`, `SessionRequest`, `RecordAck`, ...) with fields in spec order and spec names, in `codec/frames.py`; TLVs are in `codec/tlv.py`. `FrameCodec` implements `Codec` over `decode_frame` and `encode_frame`. The transport keeps the spec 5.4 order by calling `decode_envelope`, then its own steps 6 and 7, then `decode_body`, so it still has the header when a `DecodeError` asks for ERROR (decision 0010). `encode(decode(x)) == x` for every valid vector, and for every frame the decoder accepts: unknown optional TLVs are kept as `Tlv` values in wire order, and the encoder refuses (`ValueError`) any frame the decoder would reject (decision 0009).

### 6.3 Pure state machines (`pyrsos/state/`)

```python
@dataclass(frozen=True, slots=True)
class Event: ...  # FrameReceived, TimerFired, LocalRequest, JobEvent, AppDecision


@dataclass(frozen=True, slots=True)
class Action: ...  # SendFrame, StartTimer, CancelTimer, DeliverRecord, Notify, Close


@dataclass(frozen=True, slots=True)
class SendFrame(Action):
    frame: Frame
    robust: bool = True  # must use the link profile's robust mode
    priority: int = 0  # 0 control, 1 interactive, 2 normal, 3 bulk


@dataclass(frozen=True, slots=True)
class StartTimer(Action):
    name: str
    at_ms: int  # absolute monotonic deadline


@dataclass(frozen=True, slots=True)
class CancelTimer(Action):
    name: str


@dataclass(frozen=True, slots=True)
class StartBackoff(Action):
    name: str
    base_ms: int  # the timer fires at now + base_ms + a random delay
    jitter_ms: int  # from 0 to jitter_ms, drawn by the runtime (full jitter, spec 6.2)


@dataclass(frozen=True, slots=True)
class Notify(Action):
    kind: str  # e.g. "connected", "rejected", "unsupported_feature", "closed"
    reason: int | None = None
    retry_after_s: int | None = None


@dataclass(frozen=True, slots=True)
class TimerFired(Event):
    name: str
    now_ms: int


@dataclass(frozen=True, slots=True)
class Step[S]:
    state: S  # the machine's new immutable state
    actions: tuple[Action, ...] = ()


class Machine[S, E: Event](Protocol):
    """One machine type per state type S and event type E, so a machine can
    never be handed another machine's state or events (decision 0005)."""

    def step(self, state: S, event: E, now_ms: int) -> Step[S]:
        """Pure: same inputs give the same outputs. No I/O, no clock, no randomness
        except through values carried in the event."""
```

Random values the spec requires are drawn by the runtime from the run's seed, so every simulator run replays exactly: Session ID halves and Request IDs arrive in events, and backoff jitter is drawn when the runtime executes a `StartBackoff` action.

`state/session.py` holds the initiator and responder machines of spec 9.1 and 9.2 (decision 0023), one test per table row in `tests/unit/state/test_session.py`. They build frames with sequence number 0; the runtime stamps each new frame with the next number of its sequence space when sending it (spec 4.4, T3.6). Records and channels are other machines, which talk to the session machines through events (`RecordsOutstanding`, `QsyEnded`) and actions (`Delivered`). Keepalive and silence detection are part of the session machines (decision 0027): the runtime reports each frame it sends on the session with `FrameSent` and each duplicate with `DuplicateReceived`, and answers a RESUME for a session the station does not hold with `UnknownResume`.

`state/errors.py` sends ERROR for a frame of the session whose validation asked for one (`Offence`), at most once per offending sequence number and never for an ERROR, and reports a received ERROR without acting on it. `state/identification.py` sends CALLSIGN\_ID when the station's callsign has not been on the air for the configured interval, and once more at the end of the session if the operator's rules require it; the runtime reports every discovery frame, DISCONNECT or CALLSIGN\_ID it sends with `CallsignSent` (decision 0028).

`state/beacon.py`, `state/presence.py` and `state/access.py` cover spec 6.1, 6.2 and the start-up silence of 4.4 (decision 0024). The beacon scheduler draws each interval uniformly from 0.75 to 1.25 times N x T_b / C through `StartBackoff`, advertises a TTL of at least 2.5 times that, waits for the start-up silence before the first beacon, holds back at the start and when more stations are heard (decision 0129), and stays off until the operator turns it on. On a real radio at least ten minutes pass between two beacons, counted from when one was on the air (decision 0148). `StartupSilence` tells the runtime to hold every discovery-envelope frame until the silence ends. The presence table derives recent, stale and expired from any valid frame, and marks a station reachable only after a two-way exchange. Channel access waits for the listen period and a random backoff, starts over when the channel turns busy, and gives up after the maximum deferral. `tests/sim_harness.py` runs one machine on a simulated station until the transport runtime (T3.6) does.

`state/channels.py` manages the channels of one session (decision 0025): the setup channels numbered from 1 in request order, CHANNEL\_OPEN in the station's own number range, CHANNEL\_OPEN\_REPLY with the spec 7.1 status codes, and CHANNEL\_CLOSE answered by the peer. A critical application parameter the profile does not read refuses the channel (status 2) or makes the opener close it (reason 1), as spec 5.7 says. Every way a channel closes produces `ChannelClosed`, on which the record machines end the channel's records REJECTED 0x03.

`state/records.py` holds the record sender of a session (decisions 0033, 0034): RECORD\_SINGLE or MTU-filling fragments, record IDs per channel from 0, new fragments within the peer's credit, the ACK timer of spec A.4 started when the polled frame is on the air, resending only fragments not yet held, and the endings of spec 7.6. `state/receiver.py` is its counterpart (decision 0037): reassembly in any order, the limits of spec 7.3, the record-ID window with never-seen IDs behind the newest treated as new, the finished cache, and delivery to the application exactly once. It acknowledges with aggregated RECORD\_ACKs on POLL and on LINK\_PROBE, replacing any of the session's ACKs still queued (decision 0038); after a POLL the runtime gives the peer the floor. Applications register a handler per profile (`register_application`) and answer each record at once or later through `answer_record`; without an answer in 30 s the record ends REJECTED 0x84 (decision 0039). Credit follows decision 0040: the receiver advertises free bytes in full-size fragments, limited to the fragments its incomplete records miss when every slot is taken; the sender takes the newest advertisement and probes while it is 0. A record can be cancelled or given an expiry; RECORD\_CANCEL is answered REJECTED 0x05, or ACCEPTED if the application already took it (decision 0041). `state/datagrams.py` sends and receives DATAGRAM frames when the session negotiated the capability: once, unacknowledged, without credit (decision 0043). The runtime's transmit queue (`transport/scheduler.py`) serves control first, then retransmissions, then new data by the class of its channel's application, with deficit round robin by airtime within a class and bulk paused first when link quality degrades (decision 0044). Pyrsos-SIM's receiver-driven rate control (`adapters/sim/rate.py`, Appendix A.5) picks the data mode per direction from the SNR of decoded bursts; control frames stay in mode 0 (decision 0045).

### 6.4 Modem adapter (`pyrsos/link_api/`)

All times in adapter events are in the gateway's clock domain: an adapter receives the injected `Clock` (6.1) when it is constructed, and every `at_ms` it reports is a `Clock.monotonic_ms()` value. An adapter whose modem supplies its own timestamps converts them before reporting, and states the conversion error in its timing declaration (spec 3.6). The simulator gives each station its own clock, so the same rule makes timing faults reproducible.

```python
class JobState(enum.Enum):
    ACCEPTED = "accepted"
    QUEUED = "queued"
    PTT_ON = "ptt_on"
    TX_STARTED = "tx_started"
    TX_COMPLETED = "tx_completed"
    LINK_ACKED = "link_acked"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"  # terminal


class Health(enum.Enum):
    READY = "ready"
    BUSY = "busy"
    DEGRADED = "degraded"
    RESTARTING = "restarting"
    FAILED = "failed"


class ErrorCategory(enum.Enum):
    CONFIG = "config"
    DEVICE = "device"
    MODEM = "modem"
    TIMEOUT = "timeout"
    INTERNAL = "internal"


# ProfileRef (6.2) is re-exported here.


@dataclass(frozen=True, slots=True)
class TimingDecl:
    tx_event: str  # e.g. "waveform_end"
    rx_event: str  # e.g. "frame_decoded"
    tx_uncertainty_ms: int
    rx_uncertainty_ms: int
    measured: bool


@dataclass(frozen=True, slots=True)
class AdapterCapabilities:
    api_version: int
    profiles: tuple[ProfileRef, ...]
    mtu: int
    discovery_max: int
    modes: tuple[int, ...]
    robust_mode: int
    link_arq: str  # "native" | "profile" | "none"
    soft_combining: bool
    max_queue: int
    timing: TimingDecl


@dataclass(frozen=True, slots=True)
class TxJob:
    frames: tuple[bytes, ...]  # whole Pyrsos frames for one burst
    robust: bool
    pollable_last: bool  # last frame carries POLL


@dataclass(frozen=True, slots=True)
class JobEvent:
    job_id: int
    state: JobState
    at_ms: int  # adapter monotonic timestamp
    error: ErrorCategory | None = None
    bytes_on_air: bool | None = None  # for CANCELLED


@dataclass(frozen=True, slots=True)
class RxFrame:
    data: bytes  # exactly one Pyrsos frame
    mode: int
    at_ms: int  # RX completion
    snr_db: float | None


@dataclass(frozen=True, slots=True)
class RxFailure:
    mode: int | None
    at_ms: int


@dataclass(frozen=True, slots=True)
class HealthEvent:
    health: Health
    error: ErrorCategory | None = None


@dataclass(frozen=True, slots=True)
class Metrics:
    at_ms: int
    snr_db: float | None = None
    decode_ok: int = 0
    decode_fail: int = 0
    mode: int | None = None
    goodput_bps: float | None = None
    quality: str | None = None  # "good" | "fair" | "poor" | "very_poor" | "lost"
    measured: bool = True


AdapterEvent: TypeAlias = JobEvent | RxFrame | RxFailure | HealthEvent | Metrics


class QueueFull(Exception):
    """Raised by submit() when the queue is at max_queue (backpressure)."""


class ModemAdapter(Protocol):
    async def open(self, profile: ProfileRef) -> AdapterCapabilities: ...
    async def close(self) -> None: ...
    async def submit(self, job: TxJob) -> int:
        """Returns a job ID; raises QueueFull. Never keys PTT itself: the burst is
        released only under a TxGrant from the transmit controller."""

    async def cancel(self, job_id: int) -> None: ...
    def fits(self, job: TxJob) -> bool: ...  # one burst can carry its frames
    def queue_depth(self) -> int: ...
    def events(self) -> AsyncIterator[AdapterEvent]: ...
```

`link_api/lifecycle.py` checks every adapter against items 3 to 5 of spec 3.5 (decision 0016). `JobTracker` accepts a job's events only in the order of `JobState`, with unobservable ones omitted and exactly one terminal event; `link_acked` only when the adapter declares link ARQ; timestamps that never go back; an error category only on `failed`; and `bytes_on_air` on every `cancelled`, `True` once `tx_completed` was reported. An illegal event is returned as a `Violation`, changes nothing, and is handled by the runtime as an adapter fault. `submit_job` refuses with `QueueFull` when `queue_depth()` is at `max_queue`, before calling the adapter, and registers the returned job ID before it yields. An adapter therefore MUST NOT emit any event for a job before `submit()` has returned its ID.

`adapters/fake/` is the scripted test double of this contract (decision 0017). Nothing happens on its own: a submitted job gets a script of lifecycle states, and the test emits them with `step` or `finish`; received frames, receive failures, health changes and metrics are injected the same way. Events carry the injected clock's time. The default scripts are legal lifecycles, and a test that needs a misbehaving adapter passes its own script. `link_api` re-exports `Clock` (6.1), so adapters never import the codec.

`adapters/sim/` holds the Pyrsos-SIM parameters of spec Appendix A, checked against the link profile registry, and the A.3 burst codec; the encoder refuses a burst the profile cannot carry, including one longer than 10 s in its mode. `adapters/loopback/` sends each job as one burst over a perfect in-memory link to every other attached adapter, which decodes it back into exact frames (decision 0019). It loses, delays and reorders nothing; the channel models (T2.4) and the simulator (T2.5) add that.

`adapters/sound.py` is what the adapters of modems that work on sound have in common: the queue of jobs, the job on the `AudioDevice`, and the events. `adapters/ardop/` is such a modem, for the tests alone (decision 0121): ARDOP's own, built as a library by `tools/ardop/build.sh`. No other package may import it.

`adapters/datac/` holds the modem library (decisions 0110, 0135), built from `native/modem` for each platform into `lib/`, the binding to it, `codec2.py`, and the Pyrsos-DATAC profile (decision 0112, `docs/profiles/pyrsos-datac.md`): `profile.py` its parameters, checked against the registry and the waveform, and `block.py` its block codec. `adapter.py` is the modem adapter (decision 0113): it plays a job's block on an `AudioDevice`, a robust one in the shortest mode that holds it (decision 0136) and everything in the narrow modes where the channel permits no more (decision 0137), listens in every mode at once, through a band filter and a limiter against neighbours and static (`frontend.py`, decision 0138), with a spare receiver for a burst that starts during another (`receiver.py`, decision 0114), and joins the energy detector of `busy.py` with the receivers' own to tell whether the channel is busy. `rate.py` decides the mode of each session's data (decision 0116); the station tells the adapter what a frame is with `StationRuntime.link_frame`, so that the adapter reads no frames. `gateway/sound/` is an `AudioDevice` on a real sound card, and `gateway/modem.py` runs the adapter on it in the gateway (decision 0119). `sim/audiobench.py` is an `AudioDevice` on the audio channel, in the simulator's time. The station takes the MTU, the discovery maximum, the frames of a burst, the initial record ACK timeout and the airtime of a robust burst from the adapter's capabilities (`RuntimeConfig.for_adapter`). `gateway/link.py` does this for every station and refuses, before it starts, one that offers, accepts or announces a link profile its adapter does not have. `demo/modemstation.py` is the simulated station with this adapter in it, on the simulator's own channel (decision 0117).

### 6.5 Application API (`pyrsos/transport/api.py`)

```python
class Priority(enum.IntEnum):
    INTERACTIVE = 1
    NORMAL = 2
    BULK = 3


class Outcome(enum.Enum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    DELIVERY_UNKNOWN = "delivery_unknown"
    NOT_SENT = "not_sent"


@dataclass(frozen=True, slots=True)
class RecordResult:
    outcome: Outcome
    reject_reason: int | None = None  # spec 7.4 reason byte; bit 7 = retryable


@dataclass(frozen=True, slots=True)
class IncomingRecord:
    channel: int
    record_id: int
    data: bytes
    peer: str


@dataclass(frozen=True, slots=True)
class Accept: ...


@dataclass(frozen=True, slots=True)
class Reject:
    reason: int  # 0x10-0x3F (| 0x80 if retryable)


Decision: TypeAlias = Accept | Reject
RecordHandler: TypeAlias = Callable[[IncomingRecord], Awaitable[Decision]]


@dataclass(frozen=True, slots=True)
class Progress:
    fragments_total: int
    fragments_held: int


class RecordTicket(Protocol):
    record_id: int

    def progress(self) -> Progress: ...
    async def result(self) -> RecordResult: ...
    async def cancel(self) -> None: ...


class Channel(Protocol):
    number: int
    peer: str
    peer_params: Mapping[int, bytes]  # peer's parameter TLVs (spec 6.4), read-only

    async def send_record(
        self, data: bytes, *, priority: Priority = Priority.NORMAL, expires_ms: int | None = None
    ) -> RecordTicket: ...
    async def send_datagram(self, data: bytes) -> None: ...
    async def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class AppProfile:
    profile_id: int
    version: int
    own_params: Mapping[int, bytes] = field(default_factory=lambda: MappingProxyType({}))
    on_record: RecordHandler | None = None
    on_datagram: Callable[[int, bytes], None] | None = None

    def __post_init__(self) -> None:
        # A frozen dataclass is only as immutable as its fields: copy the caller's
        # mapping into a read-only view so later changes to it cannot leak in.
        object.__setattr__(self, "own_params", MappingProxyType(dict(self.own_params)))


class Transport(Protocol):
    def register(self, profile: AppProfile) -> None: ...
    async def connect(self, peer: str, apps: Sequence[ProfileRef]) -> Sequence[Channel]: ...
```

`on_record` returning `Accept` is the application's statement that it has durably committed the record when its profile requires durability (spec 7.5). Pyrsos-IM returns it only after the SQLite transaction holding the message and its duplicate entry has committed.

### 6.6 Transmit controller (`pyrsos/gateway/txcontrol/`)

```python
class TxDenied(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason  # "not_authorized" | "band" | "duty_cycle" | "radio_unhealthy" | ...


@dataclass(frozen=True, slots=True)
class TxRequest:
    channel_profile: int
    dial_hz: int
    occupied_hz: tuple[int, int]  # audio passband relative to dial
    est_airtime_ms: int


class TxGrant(Protocol):
    async def __aenter__(self) -> TxGrant: ...
    async def __aexit__(self, *exc: object) -> None:
        """Always unkeys and verifies PTT off, even on exceptions."""


class TransmitController(Protocol):
    async def request(self, req: TxRequest) -> TxGrant:
        """Checks authorization, band edges, listen period, duty cycle, radio health;
        raises TxDenied. The grant enforces max duration with a watchdog."""

    async def emergency_stop(self) -> None: ...
```

`gateway/stationport.py` joins the runtime, the transmit controller and the modem: one burst at a time, keyed under a grant, its end reported to the runtime. The simulated station uses it too. A call that the operator sends although the channel is busy passes the busy detector there, once (decision 0130). `gateway/txcontrol/dutycycle.py` accounts the two spec 13.3 limits, and `gateway/txcontrol/controller.py` is the controller, the same over a simulated radio (`sim.py`, decision 0022) and a real one (T5.8): only the radio's PTT under it changes. `request` checks, in order: inhibit, radio health, another transmission keyed, operator authorization of the channel profile, the band edges of the occupied passband, the listen period, the key-down limit and the duty cycle; a refusal names its reason and keys nothing, and `retry_at` says when the duty cycle will allow it. A grant checks again when it keys, arms the watchdog for the planned airtime or the key-down limit, whichever is shorter, before it keys the radio, and on exit unkeys, reads PTT back and counts the key-down time; nothing else keys until the readback says released. Every other end of a transmission follows one rule: PTT released by the direct path and the modem stopped in one step, PTT read back, and the burst reported as not sent (decision 0119). A PTT that stays keyed, a key or unkey command that fails, a readback that cannot be made, a radio keyed by a command that finished after its grant ended, a radio fault or an emergency stop drops PTT by the direct path and inhibits transmission until `recovered()` reads the radio back unkeyed and healthy. A stuck PTT and an emergency stop are held for the operator: only `recover()`, the operator's recovery, lifts them, after releasing PTT again and reading it back released, and a later fault does not replace them (decision 0096). The API's stop (user and operator) and recovery (operator) reach them, with Stop and Recover on the page. A tune of the radio's built-in tuner is a grant too: its command starts the tuner, the radio ends the tune, and PTT is read back until it reads released; one still keyed at the key-down limit inhibits transmission as `tune_overrun` until a readback finds it released (decision 0090). A hold, set by the operator's Pause or while a tune is asked for and runs, refuses whatever the station sends by itself and lets a transmission under way finish (decision 0130).

### 6.7 Record ACK timer (`pyrsos/transport/acktimer.py`)

```python
@dataclass(slots=True)
class AckTimer:
    """Record ACK timeout (RFC 6298 style) with Karn's rule; spec Appendix A.4."""

    initial_ms: int = 6000
    min_ms: int = 3000
    max_ms: int = 60000
    srtt: float | None = None
    rttvar: float = 0.0
    backoff: int = 0

    def timeout_ms(self) -> int:
        base = self.initial_ms if self.srtt is None else self.srtt + 4 * self.rttvar
        return int(min(self.max_ms, max(self.min_ms, base) * (2**self.backoff)))

    def on_sample(self, rtt_ms: int, retransmitted: bool) -> None:
        if retransmitted:  # Karn: never time an ambiguous ACK
            return
        if self.srtt is None:
            self.srtt, self.rttvar = float(rtt_ms), rtt_ms / 2
        else:
            self.rttvar = 0.75 * self.rttvar + 0.25 * abs(self.srtt - rtt_ms)
            self.srtt = 0.875 * self.srtt + 0.125 * rtt_ms
        self.backoff = 0

    def on_timeout(self) -> None:
        self.backoff = min(self.backoff + 1, 6)
```

### 6.8 Anti-replay window (`pyrsos/transport/antireplay.py`)

```python
class Verdict(enum.Enum):
    ACCEPT = "accept"  # process the frame
    DUPLICATE = "duplicate"  # do not process again; only the duplicate response (spec 9.3)
    STALE = "stale"  # discard


@dataclass(slots=True)
class ReplayWindow:
    """Spec 4.4 for one sequence space (a session direction, or one source's
    discovery frames). The bitmap is one integer of ``window`` bits."""

    window: int  # from the link profile, 32 to 1024
    highest: int | None = None
    bitmap: int = 0

    def check(self, seq: int) -> Verdict: ...  # classifies, and records an accepted seq


@dataclass(slots=True)
class DiscoveryReplay:
    """One ReplayWindow per source callsign, dropped after the discovery idle limit."""

    window: int
    idle_limit_ms: int = 120_000  # spec 4.4, 9.4

    def check(self, source: str, seq: int, now_ms: int) -> Verdict: ...
    def expire(self, now_ms: int) -> None: ...
```

The transport calls `check` once per frame at step 7 of spec 5.4, after `decode_envelope` and its own step 6 and before `decode_body` (decision 0013).

The round trip is measured from the adapter's `tx_completed` event of the burst carrying POLL to the first RECORD\_ACK that covers it, so PTT and queue delay do not distort the estimate.


### 6.9 Station runtime (`pyrsos/transport/runtime.py`)

`StationRuntime` runs the machines of one station together (decision 0029). Frames that may travel together share a burst, as many as the modem says fit (decision 0115). It routes every received frame through the checks of spec 5.4 (envelope, discovery anti-replay per source, session lookup, DIR, per-session anti-replay, body) to the machines concerned; stamps each sent frame with the next number of its sequence space, the discovery space starting at a random value and each session's at 0 (spec 4.4); holds discovery frames through the start-up silence; keeps one transmit queue for the station; runs each machine's timers under that machine's ownership, with backoff jitter from the seeded random; and creates the channels, ERROR and identification machines when a session comes up and ends them, final CALLSIGN\_ID included, before a closed session is dropped. It is synchronous: events are queued and handled one at a time in arrival order. Time comes from the station's clock, timers from an injected scheduler, and the radio from a `RadioPort` that keys only through the transmit controller, so the simulator drives it in virtual time (`tests/sim_runtime.py`). Before every burst it runs channel access (decision 0024), fed by the adapter's busy detector through `channel_busy`: `busy` and `ready` health events (spec 3.5 item 6). A closed session's queued frames are dropped, except the answer to its DISCONNECT and the final CALLSIGN\_ID (decision 0031). `leave(key)` ends a session without sending anything, for a station that goes to another frequency (decision 0128). Applications come and go with `serve` and `withdraw`, and their channels are opened and closed while a session runs, `open_channel` and `close_channel` (decision 0168).
### 6.10 Gateway (`pyrsos/gateway/`) and demo (`pyrsos/demo/`)

What M5 built around the runtime, each part with the decision that records it:

| Module | What it does | Decisions |
| --- | --- | --- |
| `gateway/config.py`, `devices.py` | The station file: one TOML file read and checked in full before anything opens; devices found again by identifier, or by a name only one device has | 0052 |
| `gateway/radio/`, `gateway/setup.py`, `gateway/ptt_test.py`, `gateway/ending.py`, `gateway/__main__.py` | The radio's serial port owned by the gateway and relayed to `rigctld` (decision 0087), and its PTT keyed on that port or by CAT and read back from the radio past Hamlib's caches (decision 0088). The station's radio side and its connection manager (`radio/station.py`), shared by the gateway process for a real station and the PTT test (decision 0089). Station setup: radio profiles shipped as data files, each held to its Hamlib model; discovery of USB serial ports and sound cards by stable identity on Linux and Windows, paired by their place in the USB tree, with the profiles each radio's USB identity suggests; the installed Hamlib's models; `rigctld` with the serial lines held low, its client, the connection manager and the read-only connection test; the setup wizard | 0084, 0085, 0087, 0088, 0089, 0090, 0152, 0153 |
| `gateway/startup.py`, `logs.py`, `clock.py` | Start-up in order: file, logs, store, radio, PTT released and verified, radio check, then the runtime; logs name version and commit; the real clocks | 0052, 0055 |
| `gateway/store/` | SQLite in WAL mode with full sync; numbered migrations; one transaction per received message and its duplicate entry; the outbox; Session ID halves held for a full horizon of running time; every call under one lock; its files are closed to other users of the computer | 0050, 0053, 0057 |
| `apps/im/` | Pyrsos-IM codec, calling frequencies, inbox and outbox: the UID stored before any send, states as spec 10.4, one conditional update per change | 0049, 0051, 0064, 0132 |
| `gateway/im.py` | Joins inbox, outbox, runtime and store; sends through the scheduler, never from inside the runtime's event handling | 0051, 0063 |
| `gateway/api/` | REST API: bearer tokens, roles, idempotency keys, rate limits, localhost unless opened to the local network, TLS beyond it; no token on the gateway's own computer | 0054, 0055, 0145, 0146 |
| `gateway/apps.py`, `airtime.py`, `appfile.py`, `appbox.py`, `api/apps.py`, `ui/apps.js` | Apps that an operator adds: the file that names one, its records and settings in the store, sending over a channel of its own, the endpoints, the box it runs in and its place on the page, and its time on the air. | 0168 |
| `gateway/network.py` | Where the gateway listens: its own computer, or the local network by the operator's choice, which starts the listening again and not the radio | 0146 |
| `transport/sequence.py` | The numbers of a station's discovery frames, kept over a restart | 0161 |
| `recent.py` | Lists of what happened lately, for operators and tests, with an upper limit | 0156 |
| `gateway/record.py`, `report.py` | The station's record of what it sent, heard and did, and the command that packs it for sending | 0147 |
| `gateway/events.py` | The event stream of spec 13.2 over WebSocket, resumable within a gateway run | 0056, 0058 |
| `gateway/ui/` | The web interface: one page of the gateway with an area for Pyrsos-IM, no external resources, in English and Greek, strict content policy, help that the tests hold to the code; per station, last heard, two-way contact and the modem's last measurement with its age | 0059, 0060, 0062, 0068, 0132, 0143 |
| `demo/` | Two gateways linked by the simulator in real time, and the simulated-station glue the tests share | 0059, 0060, 0065 |
| `start_menu.py`, `windows_tray.py`, `linux_desktop.py`, `gateway/packaged.py`, `tools/installer/` | The installer for Windows and the packages for Debian, what their icons start, the flame beside the clock on Windows, and what an installed Pyrsos knows of itself | 0162, 0165, 0166 |

## 7. Testing and CI

Every spec rule is tested at the cheapest level that can prove it, and every conformance catalogue ID (spec 14.4) maps to exactly one named test, so coverage of the specification is measurable, not assumed.

### 7.1 Test levels

| Level | Location | What it proves | Tools |
| --- | --- | --- | --- |
| Vectors | `tests/conformance/test_vectors.py` | Byte-exact encode and decode of every valid vector; every invalid vector rejected with the stated action | `tests/vector_runner.py` over any `Codec` (decision 0012), pytest |
| Unit | `tests/unit/` | Single functions: CRC, callsign rules, anti-replay, bitmap logic, ACK timer | pytest |
| Property | `tests/property/` | Round-trip `decode(encode(f)) == f` for generated frames; decoder never crashes or over-allocates on arbitrary bytes; anti-replay never accepts a duplicate | hypothesis |
| State machine | `tests/unit/state/` | Every row of the spec state tables, as table-driven tests (state, event) -> (actions, next state) | pytest |
| Simulation | `tests/sim/` | Multi-station scenarios with fault injection; invariants of spec 14.3 checked after every run | `pyrsos.sim` runner |
| Conformance | `tests/conformance/` | One test per catalogue ID, named `test_C01_crc_check_value` and so on | pytest markers `@pytest.mark.conformance("C01")` |

### 7.2 Simulator scenarios

A scenario is a Python function of a seed: it builds the stations and their configuration, the channel model per path (independent loss, Gilbert-Elliott parameters, delay, asymmetric settings), injects faults at chosen times, drives the actions (connect, send records, disconnect, restart) and checks the invariants after the run. Three sets exist: the session scenarios S01 to S10 (`tests/scenarios.py`), the record scenario (`tests/scenarios_records.py`) and the M5 scenario of two whole gateways (`tests/scenarios_m5.py`, decision 0065). `PYRSOS_SCENARIO_SEEDS` sets how many seeds run: a few in CI (20 for sessions, 5 for M5), 2,000 nightly for sessions and records, 200 for M5. A failing seed is reported by number, and runs from it are reproducible. With `PYRSOS_STATIONS=modem` the stations of these sets, and of the conformance and QSY tests, have the real modem (decision 0117): one seed in CI, 4 nightly, and 20 of the two gateways over fading channels.

`sim/channel.py` provides the channel models (decision 0020). Each direction of each station pair is a separate path with its own model, applied per burst in this order: Gilbert-Elliott fading in continuous time (exponential good and bad durations, so fades last seconds to minutes whatever the traffic), independent loss, delay with uniform jitter, reordering by holding a burst back, and duplication. A station that transmits at any time during an arrival does not hear it (half-duplex). With more stations (decisions 0097, 0098), a path can be declared not audible, which makes hidden terminals, and arrivals at one receiver whose interiors overlap collide: one survives only if its signal-to-noise ratio beats each of the others by the capture margin (6 dB by default), and a collided burst is sensed, reported as an undecodable burst and written to the capture as `collided`. Every station is on a dial frequency, the discovery frequency to begin with, and retunes with a settle time during which it hears nothing and may not transmit (decision 0099); a burst is on its sender's frequency, reaches only stations that stayed on it for the whole arrival, and collides only with bursts on the same frequency. A path's fading timeline has its own random stream and depends only on time, and each burst's effects are keyed by the seed, the path and its send time, so the same seed gives the same deliveries and a path's conditions never depend on other traffic.

`sim/runner.py` is the discrete-event runner (decision 0021). A `Simulation` owns true time and a queue of timed actions; `run` executes them in time order, and actions due at the same time in the order they were scheduled. Each station reads time through its own `StationClock` (`sim/clock.py`) with an offset and a drift, and transmits through a `SimAdapter` (`sim/station.py`) that applies the Appendix A.2 airtime and A.4 PTT latencies and sends its bursts through the channel. Every frame a station sends, receives, misses while transmitting or loses in a collision is written to the run's `.pyrcap` capture (`sim/capture.py`), JSON Lines with sorted keys, so the same seed gives the same bytes. `ReplayAdapter` (`sim/replay.py`) plays one station's received frames from a capture back as adapter events, without the channel.


`tests/scenarios.py` runs the session scenarios S01 to S10 with full station runtimes on the simulator, one seed at a time, and checks invariants 1, 2 and 5 to 7 of spec 14.3 on every run (decision 0031). CI runs 20 seeds per scenario; the nightly job and the M3 gate run 2,000.
### 7.3 Fuzzing

- Hypothesis-driven structured fuzzing of every decoder (`tests/property/test_fuzz_decoders.py`) runs in CI with 1,000 cases per decoder. Inputs are arbitrary bytes, frames resealed with a valid CRC around random payloads, and golden vectors with bytes changed and the CRC recomputed, so they reach the body parsers.
- Every case must end in a result that re-encodes to the same bytes or in `DecodeError`, within 500 ms and within an allocation of 4 KiB plus 128 bytes per input byte, measured with `tracemalloc` (decision 0014). No declared length or count can make a decoder allocate beyond its input.
- A nightly job (`.github/workflows/nightly.yml`) runs 100,000 cases per decoder, the M1 gate budget, and the other property tests with the `nightly` Hypothesis profile. Any crash, hang or allocation over the bound becomes an `@example` regression test with the minimal failing input.

### 7.4 CI gates (every pull request)

1. `ruff check` and `ruff format --check`.
2. `mypy --strict src/ tools/`.
3. Import-boundary check (section 5).
4. `python vectors/generate_vectors.py`, then `python vectors/generate_datac_vectors.py`, and a check that the committed JSON is unchanged.
5. `pytest` on Python 3.12 and 3.13, with the scenario seeds of section 7.2; every test has a 120 s limit, so a test that hangs fails by name (decision 0058).
6. Coverage at least 95% for `codec` and `state`, 90% for `transport` and `apps`, 80% overall.
7. Every conformance ID required by the enforced milestone (now M7) has a passing test.
8. DCO sign-off on every commit.
9. The Rust codec (`rust/pyrsos-codec`, T0.4): `cargo fmt --check`, `cargo clippy -D warnings`, every golden vector, and agreement with the Python codec on 20,000 mutated frames (`tools/codec_diff.py`).
10. The `gateway` extra installs on its own in a clean environment and its modules import (decision 0055).
11. The demo works on Linux, Windows and macOS: its tests and the gateway's pass, and `tools/ci/demo_smoke.py` runs the real demo as a browser would (pages, event streams, a session, a message delivered and announced) (decision 0067).
12. The web interface in a real browser: `tests/e2e` drives the interface's JavaScript in Chromium against the demo, two operators talking and the messages read page by page, and against the gateway in setup mode, a station set up against an emulated radio through Hamlib's real `rigctld`; it fails rather than skips if the browser or Hamlib is missing (decisions 0092, 0094).
13. The station tests of the catalogue on the real modem, one seed each (decision 0117).
14. The modem library: the shipped files, built again from `native/modem`, are the same bytes, and its tests pass on Linux, on x86-64 and on ARM, on Windows and on macOS (decision 0135). The same holds for the C part of the sound on macOS, and there two gateways exchange messages through CoreAudio and a virtual sound card (decision 0183).
15. The Windows installer is built, and on Windows installed, used and removed (`tools/ci/installer_smoke.py`, decision 0162).
16. The packages for Debian are built, and on x86-64 and on ARM installed, used and removed (`tools/ci/deb_smoke.py`, decision 0166).
17. The app for macOS is built, and on macOS installed, used and removed (`tools/ci/mac_smoke.py`, decision 0184). The gateway's tests of its port pass with the Hamlib in it.

The nightly workflow runs the long checks, each test with a 2-hour limit (decision 0061): 100,000 fuzzed inputs per decoder, the session scenarios over 2,000 seeds, the record scenario over 2,000, the M5 scenario over 200, and 500,000 mutated frames through both codecs. Two more jobs run the station tests on real modems: Pyrsos-DATAC (decision 0117), on a narrow channel too (decision 0137), and ARDOP, which is built from its pinned source there and nowhere else in CI (decision 0121). When all of it passes and `main` has something newer, the Windows installer and the packages are built from it and published as the pre-release `nightly` (decision 0167).

## 8. Task plan

Development starts with T0.1 and proceeds in order; each task fits one working session and ends with tests passing. Milestones match spec 15.2, and a milestone's gate must be green before the next milestone starts (T0.4 runs in parallel once T1.6 is done).

### M0 Bootstrap

| ID | Task | Done when |
| --- | --- | --- |
| T0.1 | Create the public repository from the bootstrap bundle (README, CONTRIBUTING with DCO, PROTOCOL-PLEDGE, pyproject, vectors); add the official AGPL-3.0 and CC BY-SA 4.0 licence texts | Repository public; `uv sync` works |
| T0.2 | CI workflow with the gates of 7.4 (gates without code pass trivially) | Green pipeline on `main` |
| T0.3 | Export both documents to `docs/spec/` and `docs/guide/` as Markdown; registry files for profiles `0x0001` and `0x8001` | Files committed |
| T0.4 | Rust `pyrsos-codec`: envelopes, all frame bodies, vectors test | Rust passes every vector; spec becomes a public interoperability freeze |

### M1 Codecs

| ID | Task | Done when |
| --- | --- | --- |
| T1.1 | Interfaces of section 6, constants, registry enums | `mypy --strict` clean |
| T1.2 | CRC-32C (table-driven plus optional accelerator); callsign validation and ordering | C01, C06, callsign-order vectors |
| T1.3 | Both envelopes, flags, validation steps 1-6 | C03 to C05 |
| T1.4 | TLV codec, BEACON, SESSION\_REQUEST/ACCEPT/REJECT, RESUME, RESUME\_ACK | Discovery vectors, C07 to C09; C05 covers X-TRAILING-001 |
| T1.5 | All session-envelope frame bodies | All session vectors; C05 covers X-TRUNC-001 |
| T1.6 | Vector conformance runner over the whole JSON file | C02; every invalid vector |
| T1.7 | Anti-replay window | A01 to A04, W vectors |
| T1.8 | Property tests and decoder fuzzing | Gate M1: no crash or over-allocation in 100,000 cases per decoder |

### M2 Adapter contract and simulation base

| ID | Task | Done when |
| --- | --- | --- |
| T2.1 | `link_api` runtime: job lifecycle validator (legal event order), backpressure | Illegal sequences rejected in tests |
| T2.2 | Fake adapter with scripted events | Used by state tests |
| T2.3 | Pyrsos-SIM burst format (Appendix A.3) and loopback adapter | Frames round-trip with exact boundaries |
| T2.4 | Channel models: independent loss, Gilbert-Elliott, delay, duplication, reordering, asymmetry, half-duplex deafness | Statistical tests within tolerance |
| T2.5 | Discrete-event runner, per-station sim clocks, seeded randomness, `.pyrcap` writer and replay | Same seed gives an identical capture |
| T2.6 | Simulated transmit controller with watchdog and duty cycle | Gate M2: K01 to K03 on the fake adapter |

### M3 Sessions, channels, liveness, recovery

| ID | Task | Done when |
| --- | --- | --- |
| T3.1 | Initiator and responder machines (spec 9.1, 9.2) including glare and duplicates | Every table row has a test |
| T3.2 | Beacons, presence states, channel-access backoff and bounded busy deferral, discovery idle limit and start-up silence | Beacon interval within the 6.2 formula in simulation; A06 |
| T3.3 | Channels: open, reply, close, number ranges, parameter TLVs | H01, H02 |
| T3.4 | Keepalive, silence detection, RESUME recovery, unknown-session fast fail | L01 to L05 |
| T3.5 | DISCONNECT, ERROR, CALLSIGN\_ID scheduling | L06, L07 |
| T3.6 | Transport runtime: per-session anti-replay, timer wheel, action executor | A05 |
| T3.7 | Session scenarios | Gate M3: S01 to S10 over 2000 seeds; invariants 1, 2, 5 to 7 |

### M4 Records, datagrams, flow control, rate

| ID | Task | Done when |
| --- | --- | --- |
| T4.1 | Record sender: SINGLE vs fragments, ACK timer (6.7), selective retransmission | R01, R04 |
| T4.2 | Receiver: reassembly, budgets (incomplete-record count and reassembly bytes, spec 7.3), record-ID window, completed cache | R02, R05, R06, R11 |
| T4.3 | RECORD\_ACK aggregation, POLL handling, piggybacking | R03, R09 |
| T4.4 | Application acceptance path (RECEIVED, ACCEPTED, REJECTED, timeout) | R07, R08 |
| T4.5 | Credit flow control | F01, F02 |
| T4.6 | Cancel, expiry, retry exhaustion | R10, R12 |
| T4.7 | Datagrams | D01 |
| T4.8 | Scheduler: priority classes, airtime-weighted fairness, quality classes | Bulk never starves interactive in simulation |
| T4.9 | Pyrsos-SIM receiver-driven rate control (Appendix A.5) | Gate M4: K04 and invariants 3, 4, 9, 10 |

### M5 Pyrsos-IM and gateway

| ID | Task | Done when |
| --- | --- | --- |
| T5.1 | Pyrsos-IM codec and strict UTF-8 validation | IM vectors |
| T5.2 | SQLite store, migrations, atomic inbox plus duplicate entry, WAL with full sync | M04, M05 |
| T5.3 | IM sender states, retry across sessions by UID, expiry | M01 to M03 |
| T5.4 | Gateway configuration (declarative station file, 4.1): a file that cannot be read in full stops the gateway before it opens any radio or audio device; start-up safety (PTT off and verified, radio check, discovery silence); logging: the first line names the version and git commit, timestamps in UTC, optional JSON Lines, size-capped rotation, and a persistent fault (radio, audio, adapter) logged once with its duration when it clears | G02 |
| T5.5 | REST API, tokens and roles, idempotency keys, rate limits | G01, G03 |
| T5.6 | WebSocket events | Events match spec 13.2 |
| T5.7 | Minimal web UI: stations, sessions, conversations | Usable end to end in the simulator |
| T5.8 | Moved after the first public release (see below): it needs real hardware in the loop, and the first release is simulation only | |
| T5.9 | End-to-end two-gateway simulation over Pyrsos-SIM | Gate M5: all M and G tests |

### After the first public release

The first public test release is simulation only. The next tasks put the gateway on a real
radio, in this order, before M6:

- **Station setup** (section 4.1): radio profiles, device discovery, audio pairing and the
  setup wizard. Profiles for 23 common radios, Linux discovery and pairing, the station file
  naming a profile and the operator endpoints are done (decision 0084), and so are the model
  list from the installed Hamlib, the `rigctld` connection manager, the connection test and the
  setup wizard that writes the first station file (decision 0085). T5.8 brings the PTT test,
  the connection manager over the gateway's own port feeding the transmit controller and the
  radio events, and the gateway process for a real station (decision 0089), and the built-in
  tuner started on the operator's request (decision 0090); level calibration
  came with the first modem, because it needs transmit audio (decisions 0088, 0132).
  Its goal: on a clean Linux machine, a radio with built-in USB is set up in under five minutes
  by choosing only its model and USB port.
- **Station setup in the browser** (decision 0094), in three pull requests: setup mode
  with its loopback checks, and a one-time code until 0163 (done); the setup endpoints on the
  setup module shared with the terminal wizard, which gains the built-in tuner step for both,
  the save and the move to normal operation (done); the setup pages with a browser test on simulated
  hardware (done); a test on a real station, the Xiegu G90 (done, docs/radios/xiegu-g90.md). The
  terminal wizard stays a full way to set up a station without a browser.
- **Message history:** a retention period for inbox, outbox and history, chosen after field use;
  pagination is done (decision 0081). The received-UID record keeps its own lifetime: deleting a
  message from the history must never delete its UID.
- **Web interface tests in CI:** done: the interface's JavaScript runs in Chromium in CI, its
  message paging included (decision 0092).
- **Store errors in the API:** done: a store failure answers 503 `store_unavailable` and is
  logged with the request it failed (decision 0093).
- **T5.8** Real transmit controller with Hamlib rigctld and serial PTT; layered PTT release (section 4), duty-cycle accounting, health monitoring during transmission; built-in tuner control with tuning carriers under the controller (spec 13.3). At start-up, a hardware-handshake model whose USB identity does not name the radio does not open its port until the station file states that its interface does not key on RTS (decision 0085). The gateway owns the radio's port and relays it to `rigctld` (decision 0087); it opens the port at start and again only to recover from a failure, never on a schedule, with `HUPCL` set so that a PTT line drops when the port closes. PTT is read back from the radio after a settling period and across a confirmation window, because Hamlib answers it from caches (decision 0088). T5.8 also builds the gateway process for a real station, which owns the radio and serves the API; until now only the demo ran a gateway (decision 0088). Done when: a hardware-in-the-loop test with a dummy load, including process kill and USB unplug while keyed, and a tune request that keys only under a grant; a radio still transmitting past the key-down limit is a fault that inhibits transmission (decision 0090).

### M6 Multi-station scenarios and QSY

M6 builds the multi-station scenarios (10 or more stations, hidden terminals, capture) and publishes a performance report. It also builds QSY (spec 12) on Pyrsos-SIM; the scenarios run with and without QSY, the report states the difference, and the catalogue claims the `qsy` extension when the gate closes (decision 0011). QSY stays off on air until the M8 review clears it. The simulator is built first, then QSY on it, then the measurements; T6.2 and T6.5 exercise the existing adapter timing contract (spec 3.6) for retuning and QSY, without changing it.

M6 is closed with two parts of its gate not met, by decision 0109: the reliability targets of decision 0106, and beacon occupancy within its target at every station (spec 15.2). The targets stay, and the open issues of the [performance report](../reports/m6-performance.md) are inputs to M7. T7.7 measured them again with a real modem's times: [report](../reports/m7-many-stations.md).

| ID | Task | Done when |
| --- | --- | --- |
| T6.1 | Channel for many stations: audible paths, collisions of overlapping arrivals, capture by signal-to-noise margin, `collided` capture records (decision 0097) | Collision and capture tests; hidden-terminal topology test; a path's fading at a given time, and each burst's loss, jitter, reordering, duplication and signal-to-noise spread for a given send time, are the same whatever other traffic is sent; a second burst on a path at the same send time is refused |
| T6.2 | Frequencies in the simulator: each station tuned to a dial frequency, arrivals heard and overlapping only on the same frequency, retuning with its settle time in the simulated adapter | A station off frequency hears nothing; retune timing within the adapter's declared bound |
| T6.3 | Candidate reachability: how a station treats a candidate it cannot reach without a tuning carrier, since none may be keyed during a rendezvous (spec 12.3, 13.3, 16.1) | Decided (decision 0100): the operator declares where the station transmits without a tuning carrier; a candidate whose whole occupied passband is not inside one of those ranges is not used, and none declared means no QSY for that station. Tested in T6.4 |
| T6.4 | QSY state machines in `state/qsy` (spec 12.3 to 12.6): initiator and responder, duplicates and conflicts, failure back to the discovery channel with RESUME cause 1 | Every row of spec 12.6 has a test; Q01 to Q03 |
| T6.5 | QSY timing: the anchors, the delay bound, an adapter that does not meet the timing bound | Q04 (timing error 0 to 5 s), Q05 |
| T6.6 | Multi-station scenarios: 10 or more stations, simultaneous beacons and requests, hidden terminals, capture, each run with and without QSY on the same seeds and configuration; all traffic is scheduled from the scenario's own stream before the run, and channel conditions do not depend on traffic (decision 0097), so the two runs differ only in what the protocol does | Invariants of spec 14.3 hold over the nightly seed count |
| T6.7 | Performance report from T6.6. Metrics defined before measuring: delivery ratio (records accepted over records submitted), latency (submission to ACCEPTED, with undelivered records counted separately, never as a latency), airtime per accepted record (collided transmissions included), collision rate (collided arrivals over arrivals heard, after deafness), QSY control airtime (QSY frames, LINK_PROBE and LINK_PROBE_REPLY carrying a transition ID, and RESUME with cause 1), and QSY interruption time (each session's time without data from QSY_PROPOSE to CONNECTED); for both QSY measures, failed transactions are included and also reported separately | Gate M6: report published, Q01 to Q05 pass, catalogue claims `qsy` |

### M7 First real link profile

M7 evaluates open modems, writes the first link profile meant for the air and runs Pyrsos-IM over it: first through a simulated radio channel, then through sound cards and a radio into a dummy load. Its gate is that of spec 15.2: one registered profile passes K04 and K05 in a Watterson simulation. Pyrsos-DATAC meets it (decision 0142). Nothing is sent on the air in M7; that waits for the review of M8.

Rules for every task:

- A channel simulator or bench is trusted only after it reproduces published figures for a known modem.
- The adapter of a modem that can run without a sound card and faster than real time runs in CI that way.
- Results that did not work out are kept in decision notes with the ones that did.
- Timers, pacing (decision 0107) and the spacing of COMMIT change only from measurements of the profile. The targets of decision 0106 stay.

| ID | Task | Done when |
| --- | --- | --- |
| T7.1 | Modem evaluation at the desk. Candidates: the raw data modes of the codec2 library, Mercury, ARDOP and FreeDATA. Criteria: those of spec 15.2, 3.5 and 11, and four questions: can a caller send and receive single frames without the modem's own connection; how soon and how reliably a busy channel is sensed; does the receiver follow a mode with another bandwidth; can the audio offset be set for each transmission. It includes a trial of the leading candidate between two programs on one computer through virtual sound devices | A decision note answers every question for each candidate, says which answers were measured and which were read, and chooses the first waveform and the software that produces it |
| T7.2 | Audio channel bench: a Watterson channel between modems, with noise, fading, frequency offset and overlapping signals, without real time | It reproduces the published packet results of the chosen waveform at their signal-to-noise ratios, or the difference is explained; a short form runs in CI |
| T7.3 | The link profile, under an experimental ID: length and padding, MTU and segmentation, robust mode, mode ladder with the occupied bandwidth of each mode, burst limits, half-duplex timing, link ARQ or none (spec 11) | Every item of spec 11.8 is written, with golden vectors for its framing |
| T7.4 | The modem adapter: exact frames, job events, cancellation, backpressure, health, busy detection, SNR and the timing declaration (spec 3.5, 3.6). The modem never keys the radio; PTT stays with the transmit controller | K01 to K03 pass on it in the bench; its detection delay and timing bounds are measured and declared |
| T7.5 | Rate control over the profile's ladder, the mode limited by what the channel profile allows as well as by link quality | K04 in the bench, including a change of occupied bandwidth and its rollback |
| T7.6 | Pyrsos-IM between two gateways over the profile in the bench; the transport and Pyrsos-IM tests on two adapters | K05; each message delivered once over fading channels, across lost links and restarts |
| T7.7 | The simulator recalibrated with the profile's airtimes, bandwidths, detection delay and interference, including which of two overlapping bursts is received (decisions 0113, 0114), and the twelve-station runs of M6 repeated | A report against decision 0106 and the beacon target; each open issue of the M6 report is decided, or carried on with its reason |
| T7.8 | The modem on sound cards in the gateway: the devices station setup found, playback and capture, and the order of PTT, audio and release under the transmit controller. Before anything else, a station offers and accepts only link profiles its adapter has (decision 0117) | A station with a link profile its adapter does not have is refused at start, with a test; two gateways on one computer exchange messages through sound devices; losing the sound device during a transmission releases PTT |
| T7.9 | Station setup for the modem: the radio's data mode set and read back, the receive level found by the gateway, a guided check of the transmit level, and the bands of Pyrsos-IM (decisions 0088, 0132) | It works in the browser and in the terminal, and the levels are stored with the station |
| T7.10 | Hardware session on the maintainer's station: levels, spectrum, PTT timing, and faults during a transmission; in the same sitting, the Windows measurements of decision 0095 point 3. A test between two radios through attenuators is made when a second radio is available; it is not part of the gate | The results are in `docs/radios/` and in decision notes, and what was not tested is said to be unverified. The session on the radio was on 2026-12-25 (decision 0134); the spectrum, PTT timing and the Windows measurements are open |
| T7.11 | Registration: the profile's definition, golden vectors and failure tests published, with an ID in the interoperable range (decision 0142) | Gate M7: the registered profile passes K04 and K05 in the Watterson bench, and every item of spec 11.8 is defined |
| T7.12 | QSY in the gateway: the radio's dial moved and brought back for a session, the operator's request on the page and what became of it, and a dial turned by hand meanwhile (decision 0133). The operator of the other station is asked, or lets it go along by itself inside the band (decision 0170) | Two gateways on emulated radios move, exchange a message and return; a move that one radio cannot make brings both back; the dial is never taken from the operator |
| T7.13 | A codec2 library of our own: 1.3.0 pinned, with a faster search for bursts, and the settings of every mode of Pyrsos-DATAC | The same samples as codec2, but for rounding, and the same decisions for the modes it has; an operator gets it without a compiler |
| T7.14 | Short bursts in Pyrsos-DATAC: 54 and 30 bytes on the carriers of DATAC3, for calls, beacons and acknowledgements (decision 0136) | K04 and K05 with them, and the twelve-station runs of T7.7 repeated |
| T7.15 | A narrow mode in Pyrsos-DATAC: DATAC4 and a short burst on its carriers, used where only a narrow signal is allowed; every station listens for it (decision 0137) | K04 and K05 in the narrow mode; a normal station hears a call in it |
| T7.16 | A band filter and a limiter before the receivers of Pyrsos-DATAC, against strong neighbours and static (decision 0138) | More bursts received with either beside the signal and none fewer without, with the static of a real receiver too; the figures of the model and the rate control measured with it |
| T7.17 | Answering calls: the operator accepts or declines a call on the page, or lets the station answer by itself, and sees the calls he missed (decision 0139) | Two gateways in the browser: a call accepted, one declined and one missed; the choice holds over a restart |
| T7.18 | The station's own beacons, which the operator turns on, never closer than ten minutes (decision 0148) | Two stations in simulation, one of them listening: it lists the other without a break; the choice holds over a restart |
| T7.19 | The gateway says when there is a newer version, once a day until the operator turns that off, or when he asks (decision 0149); its page brings its own fonts | It works without internet; nothing about the station is sent |
| T7.20 | The modem library on Windows, the first part of Windows on real radios (decision 0151) | The modem's tests pass on Windows in CI with the shipped library, which its source makes byte for byte |
| T7.21 | Finding the radio's serial port and sound card on Windows (decision 0152) | The same radios are found and paired as on Linux, from device trees written as Windows lists them; CI asks a real Windows for its devices |
| T7.22 | The radio's serial port, PTT and `rigctld` on Windows (decision 0153) | Hamlib's `rigctld` for Windows reads, keys and releases an emulated radio through it; on the G90, the radio returns to receive after the gateway is killed and after the USB cable is pulled |
| T7.23 | The sound card and its volumes on Windows (decision 0154) | On a USB sound card: bursts whole and their times within the declared bounds, volumes read back as set, automatic gain off, a pulled card noticed and opened again |
| T7.24 | The gateway as a whole on Windows: start and end, sign-in on the same computer, the local network, and the one-line installation of a station (decision 0155) | On the G90: a station installed by the one line, set up in the browser, and a call that goes out whole; stopped with Ctrl+C and by closing its window, the radio returns to receive |
| T7.25 | An installer for Windows: one file, and icons in the Start menu (decision 0162) | CI installs it on Windows and uses it; on the G90: a station installed by it, set up in the browser, and a call that goes out whole |
| T7.26 | Packages for Debian, Ubuntu and Raspberry Pi OS, and an end on the page (decisions 0165, 0166) | CI installs each on its own architecture and uses it; on the G90 with a Raspberry Pi: a station installed by it, set up in the browser, and a call that goes out whole |
| T7.27 | A nightly build to download, beside the releases (decision 0167) | It goes out only after the long tests of `main`, and only while `main` talks on the air with the last release |
| T7.28 | Apps on the gateway's page (decision 0168): 1. channels opened and closed while a session runs; 2. the apps and their data; 3. the app's box and the page; 4. its airtime; 5. an example app and a guide for developers; 6. apps that come with the gateway (decision 0172); 7. registered apps, and a folder of apps to download (decision 0173) | 1: a session with Pyrsos-IM opens a channel for another application, both exchange records, and a station without it refuses the channel and goes on with Pyrsos-IM. 2: records go from app to app between two gateways in simulation, also over a restart, a refusal and a link that recovers. 3: a page that tries to get out of the box does not, in CI. 4: an app that has used its time sends nothing more. 5: the example exchanges records between the two stations of the demo in CI on Linux and Windows. 6: a new gateway has the station map, on, and an update of the gateway brings its new release. 7: a registered number is taken only from the app it was given to, and two stations play a game of the folder in CI |
| T7.29 | The help of the gateway's page by topics (decision 0174) | Every name that the help gives to a button, a switch or a list is on the page, in each language, in CI; in a browser it opens at the area in use, and works on a narrow screen |
| T7.30 | A prefix and a suffix for the callsign, on the page (decision 0175) | The gateway starts anew with the chosen callsign in the same program, on the same emulated radio and sound card, in CI |
| T7.31 | More that an app may ask for, and an app that uses it (decision 0176) | In a browser, between two stations: an app saves a file and calls a station only after the operator agrees |
| T7.32 | File Transfer, and the transfer that an operator approves (decision 0177) | In a browser, between two stations: a file that was stopped goes on from the pieces that are there and arrives whole. In simulation: no transfer on a calling frequency |
| T7.33 | Packed records (decision 0178) | In simulation: a record arrives whether both stations take packed ones, one of them, or none; the vectors in both codecs |
| T7.34 | EmComm Map, which comes with the gateway: points on a map that stations keep together (`docs/profiles/emcomm-map.md`) | In a browser, between two stations: a point arrives, the other station marks it as resolved, the first one has that, and a point that is removed goes at both |
| T7.35 | Maps with roads on the gateway, for its apps (decision 0179) | A region is cut out of a larger map on a server in the test, and has the same tiles. In a browser: EmComm Map shows its roads. On a station with internet: a map of its region is got from Protomaps |
| T7.36 | Spanish, in the gateway's page, in the apps that come with it, in its icon and in the Windows installer (decision 0143) | The tests hold Spanish to every text, as they do Greek. In a browser on a phone's width: the page opens in Spanish, and nothing of the settings stands outside them |
| T7.37 | A station starts without its radio (decision 0180) | On an emulated radio with Hamlib, in CI: the gateway starts with no radio, serves its page and grants no transmission; the radio is found once it is connected, and transmission is possible only after PTT reads back released. By the maintainer, on the G90: the same |
| T7.38 | Newer files of the apps that an operator added (decision 0181) | No server is asked before the operator allows it for that app, and no computer of his own network is. In a browser: the newer file is offered with what changes, and replaces the app only when he says so |
| T7.39 | A station on macOS, for Apple chips, not checked with a radio: 1. the radio's port, PTT and `rigctld`, and a question to the operator before anything is transmitted (decision 0182); 2. the modem library and the sound card (decision 0183); 3. an app with everything in it, the page for other devices, and sign-in for one user (decision 0184) | 1: in CI on macOS, Hamlib's `rigctld` reads, keys and releases an emulated radio through the gateway's port, `rigctld` ends with a gateway that is killed, and nothing is keyed before an operator has allowed it. 2: in CI on macOS, two gateways exchange messages through CoreAudio and a virtual sound card, burst times are within the declared bounds, and no other program can play through the card. 3: in CI on macOS, the app is installed from its disk image, a click starts the station, Quit ends it in its order, and a killed app leaves none behind |

T7.12 and T7.17 to T7.21 need no radio and do not wait for T7.10 or T7.11. T7.13 to T7.16 come before T7.11, in
their order: the registered profile has every mode a station has to listen for.

M7 is closed, by decision 0144. The spectrum, PTT timing and the Windows measurements of T7.10 stay open until before the field tests of M8.

### M8 onward

Between M7 and M8 the station parts come to Windows, measured on the maintainer's station during M7's hardware session and verified on Linux and Windows in one session before the field tests (decision 0095). Operators may already test on the air, at their own responsibility. M8 is the longer RF trials after the regulatory review, which also settle version 1 of the first link profile (decision 0142); M9 to M11 follow spec 15.2. Tasks for those milestones are written when the milestone before them closes.
