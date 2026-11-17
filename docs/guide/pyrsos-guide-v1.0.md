<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Pyrsos Implementation Guide v1.0

2026-11-17 · SV1TEU (Athanasios Antonios Georgalas)

This guide turns the Pyrsos Protocol Specification v1.0 (rev 3, `docs/spec/pyrsos-spec-v1.0.md`) into a build plan: the stack, the interfaces in code, the tests, and a numbered task list that we work through one task per session. The specification decides what goes on the wire; this guide decides how the reference implementation is built.

## 1. How to use these documents

| Document | Role | Changes through |
| --- | --- | --- |
| Pyrsos Protocol Specification v1.0 (`docs/spec/pyrsos-spec-v1.0.md`) | Normative: wire format, procedures, conformance | HEP process (spec 15.3) |
| This Implementation Guide (`docs/guide/pyrsos-guide-v1.0.md`) | Normative for the reference implementation only: stack, interfaces, layout, tasks | Normal pull requests |
| `vectors/pyrsos-v1-vectors.json` and `generate_vectors.py` | Normative test data; the file wins over any excerpt | Same change as the spec rule it tests |

When the guide and the specification disagree on anything observable on the air, the specification wins and the guide is fixed.

The Markdown files in the repository are the authoritative copies of both documents; earlier drafts kept elsewhere are historical (decision 0002).

### 1.1 How we build together

- **Repository.** Public at `github.com/gethanos/pyrsos`, default branch `main`, protected; every change through a pull request with green CI.
- **One task per session.** Each working session names one task ID from section 8 (for example `T1.3`). Claude clones the public repository in its sandbox, implements the task with its tests, runs the full test suite, and returns a patch series (`git format-patch`) plus a short summary. Thanos reviews, applies, signs off (DCO) and pushes.
- **Definition of done** for every task: code, type-checked, tests for every rule touched (with conformance IDs), vectors pass, CI green, docs updated if an interface changed.
- **Spec questions found while coding** are never resolved silently in code. Claude records the decision in a short HEP-style note in `docs/decisions/` within the same patch, and the specification is updated to match.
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
| Web UI (M5) | Static HTML/JS served by the gateway, no build step | Low maintenance; third parties can build better clients on the API |
| CI | GitHub Actions: lint, types, tests on Python 3.12 and 3.13, vectors, coverage gate | Public, free for open source |
| Platforms | Linux x86\_64 and arm64 (Raspberry Pi 4/5) first; macOS for development; Windows after M8 | Where shacks and gateways actually run |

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
| VARA | One closed implementation, gated speed and blocked integrations leave the whole community dependent on one party | Copyleft, open registry rule, Open Protocol Pledge (spec 15.3) |
| PACTOR | Memory ARQ (combining repeated copies) is a large gain on fading channels | Soft-combining hook; link retries are byte-identical (spec 11.7) |
| Winlink B2F | Stable message IDs prevent duplicates across reconnects | Pyrsos-IM 64-bit UID and duplicate store (spec 10) |
| Reticulum | A generic resource transfer frees applications from reliability code | Reliable records (spec 7) |
| Reticulum | Built-in encryption conflicts with amateur rules | No encryption; lab boundary (spec 13.6) |
| TCP | Head-of-line blocking stalls unrelated data | Sequence numbers are anti-replay only (spec 4.4) |
| TCP | Adaptive retransmission timers with Karn's rule (never time a retransmitted unit) | Record ACK timeout estimator (section 6.7 of this guide, Appendix A.4) |
| QUIC | Connection IDs, ACK ranges, and never reusing a packet number | Session ID, aggregated ACKs, new sequence for every new frame |
| IPsec / DTLS | Sliding anti-replay bitmap | Spec 4.4, vectors W-001 and W-WRAP-001 |
| FT8 / JS8Call | Shared calling frequencies saturate quickly with automatic traffic | Airtime-budgeted beacons, any-frame presence (spec 6.2) |
| FT8 | Depending on accurate UTC excludes stations without time sync | No Pyrsos function requires UTC |
| APRS digipeating | Unbounded relaying floods a channel | No relaying in v1; every retry and timer bounded |

## 4. Real RF problems and how the code handles them

Most field failures of HF data systems come from the station, not the protocol: PTT, audio levels, RF in the shack, clocks. The gateway treats each as an expected event with a defined response, and the simulator injects each one.

| Problem in the field | Symptom | Handling in Pyrsos code | Simulator fault |
| --- | --- | --- | --- |
| PTT latency and T/R relay time | First part of a burst lost; peer answers into own TX | Profile PTT latency and turnaround guard; nothing sent before the guard ends | PTT latency, turnaround |
| Stuck PTT (software crash, RF on the CAT cable) | Carrier for minutes | Transmit controller watchdog: max burst duration, PTT timeout, state readback via rigctld, unkey on any adapter or gateway fault | Adapter crash mid-burst |
| RF feedback into USB, serial or audio | CAT drops, USB resets, garbled decodes while transmitting | Adapter `degraded`/`restarting` events; radio health check before every key-up; transmission inhibited until healthy | Radio disconnect during TX |
| ALC overdrive | Splatter, wide signal, poor decodes at the peer | Station setup check in the gateway (documented audio-level procedure), metrics trend warning on low peer SNR | Not simulated (operator setup) |
| AGC recovery after own transmission | Missed start of the peer's reply | Turnaround guard includes AGC recovery | Turnaround |
| Sound-card sample-rate offset and drift | Timing drift, decode failures on long bursts | Modem responsibility; adapter reports decode failures and timing uncertainty | Timestamp error |
| Frequency offset and drift | Decode failures | Modem responsibility; channel profile tolerances | Not applicable |
| QSB fades of seconds to minutes | Burst losses in clusters | Gilbert-Elliott testing, record ARQ with backoff, recovery budget | Burst loss |
| QRM and impulsive noise | Random frame losses, false busy | Advisory channel assessment, bounded backoff, never blind retransmission | Independent loss, busy false positives |
| Asymmetric paths (power, antennas, local noise) | One side hears, the other does not | Receiver-driven rate per direction; initiator-driven recovery | Asymmetric loss |
| Hidden terminals | Collisions with stations the sender cannot hear | Randomized backoff, short bursts, no channel reservation claims | Multi-station hidden-terminal scenario |
| Long and variable delays | Premature timeouts | Adaptive ACK timeout with Karn's rule and exponential backoff | Delay distribution |
| Gateway or power restart | Lost session state, possible stuck PTT | PTT released at start-up; sessions not resumed; IM resends by UID | Gateway restart |
| Duty cycle and transmitter heating | Power fold-back, failures on long transfers | Duty-cycle limit in the transmit controller | Not simulated (configuration) |
| Unattended automatic operation | Regulatory exposure | Operator authorization per channel profile; beacons and auto-accept disabled by default | Configuration tests |

## 5. Repository layout and conventions

One repository holds the specification sources, vectors, Python packages and tests; dependencies between packages point only downward, and an import-linter check in CI enforces it.

```text
pyrsos/
  LICENSE                  AGPL-3.0-or-later (code)
  LICENSE-SPEC             CC BY-SA 4.0 (spec, registries, vectors)
  PROTOCOL-PLEDGE.md
  CONTRIBUTING.md          DCO sign-off, HEP process, task workflow
  README.md
  pyproject.toml
  docs/
    spec/                  pyrsos-spec-v1.0.md, one file per spec version; revisions in its 16.4 and git
    guide/                 pyrsos-guide-v1.0.md, this guide
    decisions/             short decision notes made while coding
    registry/              link-profiles.toml, app-profiles.toml
  vectors/
    generate_vectors.py    independent generator (never imports pyrsos)
    pyrsos-v1-vectors.json
  src/pyrsos/
    codec/                 constants, registry, clock, interface; then crc32c, callsign, envelopes, frames, tlv
    state/                 pure machines: session, channel, records, qsy, timers
    transport/             runtime wiring: anti-replay, scheduler, flow control
    link_api/              adapter protocol, job lifecycle, metrics, profiles
    adapters/              fake/, loopback/, sim/ (Pyrsos-SIM), later real modems
    apps/im/               Pyrsos-IM codec, inbox, duplicate store
    gateway/               config, api/, auth, store/, radio/, txcontrol/
    sim/                   channel models, scenarios, runner, pyrcap replay
  tests/
    conformance/           one test per catalogue ID (C01, R04, ...)
    unit/  property/  sim/
  rust/pyrsos-codec/        second independent codec (M0 gate)
```

**Allowed dependencies:** `codec` depends on nothing. `state` on `codec`. `transport` on `state`, `codec`, `link_api`. `apps` on the transport application API only. `gateway` and `sim` may use everything. `adapters` on `link_api` only.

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

Where they live: 6.1 in `codec/clock.py`, 6.2 in `codec/interface.py`, 6.3 in `state/interface.py`, 6.4 in `link_api/interface.py`, 6.5 in `transport/api.py`, 6.6 in `gateway/txcontrol/interface.py` and 6.7 in `transport/acktimer.py`; each package re-exports its public names. Wire constants are in `codec/constants.py` and the spec registries (frame types, capabilities, TLV types, reason and status codes, profile IDs) are `IntEnum`s in `codec/registry.py`. `transport/api.py` re-exports `ProfileRef`, so applications never import `link_api` (decision 0003).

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
class Frame:
    header: Header
    body: object  # one frozen dataclass per frame type, e.g. RecordAck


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
        """Steps 1-6 and 8 of spec 5.4; raises DecodeError. Session lookup,
        DIR check and anti-replay belong to the transport."""
```

Each frame body is its own frozen dataclass named after the frame type (`Beacon`, `SessionRequest`, `RecordAck`, ...) with fields in spec order and spec names. `encode(decode(x)) == x` for every valid vector.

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
class TimerFired(Event):
    name: str
    now_ms: int


@dataclass(frozen=True, slots=True)
class Step:
    state: object  # the machine's new immutable state
    actions: tuple[Action, ...] = ()


class Machine(Protocol):
    def step(self, state: object, event: Event, now_ms: int) -> Step:
        """Pure: same inputs give the same outputs. No I/O, no clock, no randomness
        except through values carried in the event."""
```

Random values the spec requires (Session ID halves, Request IDs, backoff jitter) are drawn by the runtime and passed in events, so every simulator run replays exactly from its seed.

### 6.4 Modem adapter (`pyrsos/link_api/`)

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


@dataclass(frozen=True, slots=True)
class ProfileRef:
    profile_id: int
    version: int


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
    def queue_depth(self) -> int: ...
    def events(self) -> AsyncIterator[AdapterEvent]: ...
```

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
    peer_params: dict[int, bytes]  # peer's parameter TLVs (spec 6.4)

    async def send_record(
        self, data: bytes, *, priority: Priority = Priority.NORMAL, expires_ms: int | None = None
    ) -> RecordTicket: ...
    async def send_datagram(self, data: bytes) -> None: ...
    async def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class AppProfile:
    profile_id: int
    version: int
    own_params: dict[int, bytes] = field(default_factory=dict)
    on_record: RecordHandler | None = None
    on_datagram: Callable[[int, bytes], None] | None = None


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

The round trip is measured from the adapter's `tx_completed` event of the burst carrying POLL to the first RECORD\_ACK that covers it, so PTT and queue delay do not distort the estimate.

## 7. Testing and CI

Every spec rule is tested at the cheapest level that can prove it, and every conformance catalogue ID (spec 14.4) maps to exactly one named test, so coverage of the specification is measurable, not assumed.

### 7.1 Test levels

| Level | Location | What it proves | Tools |
| --- | --- | --- | --- |
| Vectors | `tests/conformance/test_vectors.py` | Byte-exact encode and decode of every valid vector; every invalid vector rejected with the stated action | pytest, parametrized from the JSON file |
| Unit | `tests/unit/` | Single functions: CRC, callsign rules, anti-replay, bitmap logic, ACK timer | pytest |
| Property | `tests/property/` | Round-trip `decode(encode(f)) == f` for generated frames; decoder never crashes or over-allocates on arbitrary bytes; anti-replay never accepts a duplicate | hypothesis |
| State machine | `tests/unit/state/` | Every row of the spec state tables, as table-driven tests (state, event) -> (actions, next state) | pytest |
| Simulation | `tests/sim/` | Multi-station scenarios with fault injection; invariants of spec 14.3 checked after every run | `pyrsos.sim` runner |
| Conformance | `tests/conformance/` | One test per catalogue ID, named `test_C01_crc_check_value` and so on | pytest markers `@pytest.mark.conformance("C01")` |

### 7.2 Simulator scenarios

A scenario is a TOML file: stations and their configuration, channel model per path (independent loss, Gilbert-Elliott parameters, delay, asymmetric settings), faults with times, the actions to drive (connect, send N records of size S, disconnect), and the expected outcomes. The runner executes it for a list of seeds (CI: 50 seeds per scenario; nightly: 2000) and checks all invariants after each run. A failing seed is printed with a one-line command that replays it, and the run writes an `.pyrcap` capture.

### 7.3 Fuzzing

- Hypothesis-driven structured fuzzing of every decoder runs in CI with a fixed budget per test.
- A nightly job runs longer Hypothesis campaigns. Any crash, hang or allocation above the frame size becomes a regression test with the minimal failing input.

### 7.4 CI gates (every pull request)

1. `ruff check` and `ruff format --check`.
2. `mypy --strict src/`.
3. Import-boundary check (section 5).
4. `python vectors/generate_vectors.py` and a check that the committed JSON is unchanged.
5. `pytest` on Python 3.12 and 3.13, including 50-seed simulation runs.
6. Coverage at least 95% for `codec` and `state`, 90% for `transport` and `apps`, 80% overall.
7. Every conformance ID listed in the spec catalogue for the current milestone has a passing test (a script compares the IDs).
8. DCO sign-off on every commit.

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
| T1.4 | TLV codec, BEACON, SESSION\_REQUEST/ACCEPT/REJECT, RESUME, RESUME\_ACK | Discovery vectors, C07 to C09 |
| T1.5 | All session-envelope frame bodies | All session vectors |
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
| T3.2 | Beacons, presence states, channel-access backoff | Beacon interval within the 6.2 formula in simulation |
| T3.3 | Channels: open, reply, close, number ranges, parameter TLVs | H01, H02 |
| T3.4 | Keepalive, silence detection, RESUME recovery, unknown-session fast fail | L01 to L05 |
| T3.5 | DISCONNECT, ERROR, CALLSIGN\_ID scheduling | L06, L07 |
| T3.6 | Transport runtime: per-session anti-replay, timer wheel, action executor | A05 |
| T3.7 | Session scenarios | Gate M3: S01 to S10 over 2000 seeds; invariants 1, 2, 5 to 7 |

### M4 Records, datagrams, flow control, rate

| ID | Task | Done when |
| --- | --- | --- |
| T4.1 | Record sender: SINGLE vs fragments, ACK timer (6.7), selective retransmission | R01, R04 |
| T4.2 | Receiver: reassembly, budgets, record-ID window, completed cache | R02, R05, R06, R11 |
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
| T5.4 | Gateway configuration, start-up safety (PTT off, radio check), logging | G02 |
| T5.5 | REST API, tokens and roles, idempotency keys, rate limits | G01, G03 |
| T5.6 | WebSocket events | Events match spec 13.2 |
| T5.7 | Minimal web UI: stations, sessions, conversations | Usable end to end in the simulator |
| T5.8 | Real transmit controller with Hamlib rigctld and serial PTT | Hardware-in-the-loop test with a dummy load |
| T5.9 | End-to-end two-gateway simulation over Pyrsos-SIM | Gate M5: all M and G tests |

### M6 onward

M6 builds the multi-station scenarios (10 or more stations, hidden terminals, capture) and publishes a performance report. M7 evaluates real modems and registers the first interoperable link profile; M8 is RF trials after the regulatory review; M9 to M11 follow spec 15.2. Tasks for those milestones are written when M6 closes, using measurements from the simulator.
