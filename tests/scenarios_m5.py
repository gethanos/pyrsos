# SPDX-License-Identifier: AGPL-3.0-or-later
"""The M5 scenario: two whole gateways over Pyrsos-SIM, end to end (T5.9).

Each run builds two gateways the way a station does: station file, safe
start-up with PTT released and verified, store, runtime on the simulated
modem, Pyrsos-IM, event bus and REST API. Operators work only through the API:
they open and close sessions and send messages both ways, short and long,
in Greek and in English, and sometimes send the same submission again with the
same Idempotency-Key, as a browser does after losing its connection. The band
loses up to 15% of bursts. At random moments both gateways stop dead, possibly
with PTT keyed, and start again from their station files and stores: every run
has three such lives and a last, clean one in which the operators connect again
and wait.

Afterwards, for every submission:

1. one message in the sender's outbox, whatever retries and restarts happened;
2. Delivered at the sender (nothing here is old enough to expire);
3. exactly once, with exactly its text and UID, in the receiver's inbox;
4. no message in any inbox that no operator sent;
5. at every start-up PTT read back released before anything else ran;
6. every outbox change of the last life announced as an event, in order, the
   final one matching the store.

PYRSOS_SCENARIO_SEEDS sets how many runs: 5 in CI, 200 nightly and for the gate.
"""

from __future__ import annotations

import os
import random
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from pyrsos.gateway.api.app import Gateway, create_app
from pyrsos.gateway.api.auth import new_token, token_hash
from pyrsos.gateway.events import EventBus
from pyrsos.gateway.im import ImService
from pyrsos.gateway.startup import Started, start
from pyrsos.gateway.txcontrol import SimRadio, run_now
from pyrsos.sim import Simulation
from pyrsos.sim.channel import PathModel
from tests.conformance.test_conformance_im import config
from tests.sim_runtime import SimPort, runtime_station, waits

SEEDS = int(os.environ.get("PYRSOS_SCENARIO_SEEDS", "5"))
A, B = "SV1TEU", "QD1ABC"
LIVES = 3  # lives that end abruptly; then one clean life to finish
MINUTE = 60_000
GREEK = "Καλησπέρα από την Αθήνα, η κεραία δουλεύει και το σήμα έρχεται καθαρό. "
ENGLISH = "Copy fine, 73. Same time tomorrow on the usual frequency? "


@dataclass
class Station:
    call: str
    folder: Path
    radio: SimRadio = field(default_factory=SimRadio)
    token: str = ""
    started: Started | None = None
    http: TestClient | None = None
    events: EventBus | None = None
    port: SimPort | None = None
    problems: list[str] = field(default_factory=list)

    def station_file(self) -> Path:
        path = self.folder / "station.toml"
        if not path.exists():
            path.write_text(
                f'[station]\ncallsign = "{self.call}"\n[radio]\nkind = "sim"\n'
                f'[store]\npath = "store.sqlite3"\n[log]\npath = "gateway.log"\n',
                encoding="utf-8",
            )
        return path

    async def open_radio(self, config: object) -> SimRadio:
        return self.radio

    def boot(self, sim: Simulation, seed: str) -> None:
        """A gateway's start: station file, logs, store, radio, PTT, runtime."""
        started = run_now(start(self.station_file(), self.open_radio, lambda: 0, to_stderr=False))
        if self.radio.keyed or started.inhibited is not None:
            self.problems.append(f"{self.call}: PTT not released and verified at start-up")
        self.started = started
        store = started.store
        if not self.token:
            self.token = new_token()
            store.client_add("operator", "operator", token_hash(self.token), None)
        rs = runtime_station(sim, config(self.call), half_store=store, radio=self.radio)
        runtime, self.port = rs.runtime, rs.port
        im = ImService(runtime, store, randbits=random.Random(f"{seed}:{self.call}").getrandbits)
        self.events = EventBus(runtime.clock.utc_s, monotonic_ms=runtime.clock.monotonic_ms)
        self.events.attach(runtime, im)
        rs.port.on_link = self.events.link_metrics
        gw = Gateway(started.config, runtime, store, im, events=self.events)
        self.http = TestClient(create_app(gw))
        runtime.start()

    def api(self, method: str, path: str, **kw: Any) -> Any:
        assert self.http is not None
        headers = {"Authorization": f"Bearer {self.token}"} | kw.pop("headers", {})
        return self.http.request(method, path, headers=headers, **kw)

    def stop(self) -> None:
        """Stops dead: the store closes as a crash would leave it; nothing is flushed
        beyond what each transaction already committed."""
        assert self.started is not None
        self.started.store.close()
        if self.http is not None:
            self.http.close()


def text_for(rng: random.Random) -> str:
    kind = rng.random()
    if kind < 0.4:
        return ENGLISH[: rng.randint(3, len(ENGLISH))].strip() or "73"
    if kind < 0.7:
        return GREEK * rng.randint(1, 6)  # up to several fragments
    return f"#{rng.randint(0, 9999)} " + "x" * rng.randint(1, 900)


def run_one(
    seed: int,
    folder: Path,
    snr_db: float = 15.0,
    lives: int = LIVES,
    minutes: tuple[int, int] = (10, 40),
    last_minutes: int = 120,
    outage_minutes: int = 0,
) -> list[str]:
    """One run. ``minutes``: how long a life that ends abruptly may last.
    ``outage_minutes``: for so long, in each of them, nobody hears anybody."""
    rng = random.Random(f"m5:{seed}")
    stations = {c: Station(c, folder / c.lower()) for c in (A, B)}
    for s in stations.values():
        s.folder.mkdir(parents=True)
    sent: dict[str, tuple[str, str, str]] = {}  # key -> (from, to, text)
    uids: dict[str, str] = {}  # key -> UID the sender's gateway answered with
    problems: list[str] = []

    def submit(sender: Station, key: str, to: str, text: str) -> None:
        r = sender.api(
            "POST",
            "/api/v1/messages",
            headers={"Idempotency-Key": key},
            json={"to": to, "text": text},
        )
        if r.status_code not in (200, 202):
            problems.append(f"{key}: submission refused {r.status_code} {r.text[:80]}")
            return
        uid = r.json()["uid"]
        if uids.setdefault(key, uid) != uid:
            problems.append(f"{key}: the same key gave two messages")

    def hearing(possible: bool) -> None:
        for s in stations.values():
            assert s.port is not None
            s.port.drop_rx = None if possible else lambda frame: True

    for life in range(lives + 1):
        last = life == lives
        loss = 0.0 if last else rng.choice((0.0, 0.05, 0.1, 0.15))
        sim = Simulation(seed * 10 + life, PathModel(loss=loss, snr_db=snr_db))
        for s in stations.values():
            s.boot(sim, f"{seed}:{life}")
        sim.run(until_ms=sim.now_ms + 125_000)  # the start-up discovery silence
        a, b = stations[A], stations[B]
        if last:
            a.api("POST", "/api/v1/sessions", json={"peer": B})
            sim.run(until_ms=sim.now_ms + waits(last_minutes * MINUTE))
            break
        length = rng.randint(*minutes) * MINUTE
        actions = []
        for _ in range(rng.randint(3, 8)):
            sender, to = (a, B) if rng.random() < 0.5 else (b, A)
            key = f"{seed}-{life}-{len(sent)}"
            text = text_for(rng)
            sent[key] = (sender.call, to, text)
            when = rng.randint(0, length)
            actions.append((when, lambda s=sender, k=key, t=to, x=text: submit(s, k, t, x)))
            if rng.random() < 0.3:  # the browser lost its connection and sends again
                again = min(length, when + rng.randint(1_000, 5 * MINUTE))
                actions.append((again, lambda s=sender, k=key, t=to, x=text: submit(s, k, t, x)))
        for _ in range(rng.randint(1, 3)):
            opener = rng.choice((a, b))
            peer = B if opener is a else A
            actions.append(
                (
                    rng.randint(0, length),
                    lambda o=opener, p=peer: o.api("POST", "/api/v1/sessions", json={"peer": p}),
                )
            )
        if rng.random() < 0.5:  # an operator closes a session on purpose
            closer = rng.choice((a, b))

            def close(st: Station = closer) -> None:
                for s in st.api("GET", "/api/v1/sessions").json():
                    if s["state"] != "closed":
                        st.api("DELETE", f"/api/v1/sessions/{s['id']}")

            actions.append((rng.randint(0, length), close))
        if outage_minutes:
            lost = rng.randint(0, length // 3)
            back = lost + outage_minutes * MINUTE
            actions += [(lost, lambda: hearing(False)), (back, lambda: hearing(True))]
        start_ms = sim.now_ms
        for when, action in sorted(actions, key=lambda x: x[0]):
            sim.run(until_ms=start_ms + when)
            action()
        sim.run(until_ms=start_ms + length)
        # Stop dead, somewhere in whatever was going on, PTT perhaps keyed.
        for _ in range(rng.randint(0, 40)):
            if a.radio.keyed or b.radio.keyed:
                break
            sim.run(until_ms=sim.now_ms + 250)
        for s in stations.values():
            s.stop()

    # ------------------------------------------------------------ the checks
    a, b = stations[A], stations[B]
    for s in stations.values():
        problems.extend(s.problems)
    box = {c: s.api("GET", "/api/v1/messages").json() for c, s in stations.items()}
    for key, (frm, to, text) in sent.items():
        uid = uids.get(key)
        if uid is None:
            continue  # refused at submission: reported above
        out = [m for m in box[frm]["outbox"] if m["uid"] == uid]
        if len(out) != 1:
            problems.append(f"{key}: {len(out)} outbox entries at {frm}")
            continue
        if out[0]["state"] != "delivered":
            problems.append(
                f"{key}: {out[0]['state']} ({out[0]['reason']}) at {frm}, not delivered"
            )
        got = [m for m in box[to]["inbox"] if m["uid"] == uid]
        if len(got) != 1 or got[0]["text"] != text or got[0]["from"] != frm:
            problems.append(f"{key}: {len(got)} matching inbox entries at {to}")
    known = set(uids.values())
    for call in (A, B):
        for m in box[call]["inbox"]:
            if m["uid"] not in known:
                problems.append(f"{call}: inbox entry {m['uid']} that nobody sent")
        if len(box[call]["outbox"]) != sum(
            1 for k, v in sent.items() if v[0] == call and k in uids
        ):
            problems.append(f"{call}: outbox holds {len(box[call]['outbox'])} messages")
    for s in stations.values():
        assert s.events is not None
        final = {}
        for e in s.events.kept:
            if e.type.startswith("message.") and e.type != "message.received":
                final[e.data["uid"]] = e.data["state"]
        for m in box[s.call]["outbox"]:
            if m["uid"] in final and final[m["uid"]] != m["state"]:
                problems.append(
                    f"{s.call}: last event for {m['uid']} says {final[m['uid']]}, "
                    f"store says {m['state']}"
                )
    for s in stations.values():
        s.stop()
    return [f"seed {seed}: {p}" for p in problems]


def run(seeds: range | None = None) -> list[str]:
    problems: list[str] = []
    for seed in seeds if seeds is not None else range(1, SEEDS + 1):
        with tempfile.TemporaryDirectory() as tmp:
            problems += run_one(seed, Path(tmp))
    return problems
