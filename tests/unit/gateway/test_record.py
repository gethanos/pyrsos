# SPDX-License-Identifier: AGPL-3.0-or-later
"""The station's record, and the one file to send (decision 0147)."""

import json
import logging
import zipfile
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from pyrsos.codec.frames import Datagram, Frame, RecordFragment, RecordSingle, encode_frame
from pyrsos.codec.interface import SessionHeader
from pyrsos.codec.registry import FrameType
from pyrsos.gateway import record as module
from pyrsos.gateway import report
from pyrsos.gateway.config import load_config
from pyrsos.gateway.events import EventBus
from pyrsos.gateway.logs import LOGGER
from pyrsos.gateway.record import Record, record_path, told_of
from pyrsos.gateway.store import Store

ROOT = Path(__file__).resolve().parents[3]
VECTORS = json.loads((ROOT / "vectors/pyrsos-v1-vectors.json").read_text(encoding="utf-8"))


FRAMES = {v["id"]: bytes.fromhex(v["frame_hex"]) for v in VECTORS["frames_valid"]}
BEACON = FRAMES["V-BEACON-001"]


def lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_the_record_keeps_what_was_sent_heard_and_done(tmp_path: Path) -> None:
    path = record_path(tmp_path / "gateway.sqlite3")
    assert path.name == "gateway.record.jsonl"
    record = Record(path, "SV1TEU")
    logger, bus = logging.getLogger("test-record"), EventBus()
    logger.propagate = False
    logger.addHandler(record)
    bus.listeners.append(record.event)
    try:
        logger.warning("καλημέρα %d", 7)
        bus.publish("station.heard", {"callsign": "QD1ABC"})
        record.sent((BEACON,), True, 14_113_000)
        record.heard(BEACON[:-1], 4, 9.04)
    finally:
        logger.removeHandler(record)
        record.close()
    start, said, event, sent, heard = lines(path)
    assert start["kind"] == "start" and start["callsign"] == "SV1TEU" and "commit" in start
    assert (said["kind"], said["level"], said["message"]) == ("log", "WARNING", "καλημέρα 7")
    assert (event["type"], event["data"]) == ("station.heard", {"callsign": "QD1ABC"})
    (one,) = sent["frames"]
    assert one == {"what": "BEACON SV1TEU to all", "size": len(BEACON), "bytes": BEACON.hex()}
    assert (sent["dial_hz"], sent["robust"]) == (14_113_000, True)
    assert heard["what"].startswith("not valid") and (heard["mode"], heard["snr_db"]) == (4, 9.0)
    assert all(line["time"].endswith("Z") for line in (start, said, event, sent, heard))


def test_what_is_told_of_each_frame() -> None:
    told = {name: told_of(data) for name, data in FRAMES.items()}
    what = [t["what"] for t in told.values()]
    assert "SESSION_REQUEST SV1TEU to QD1ABC" in what
    assert any(w.startswith("LINK_PROBE session 3a7c51e2 number") for w in what)
    parts = [t for t in told.values() if t["what"].startswith("RECORD_FRAGMENT")]
    assert parts and all(1 <= t["part"] <= t["of"] and "record" in t for t in parts)
    assert told_of(b"\xff" * 30)["what"].startswith("not valid")


def test_no_text_of_a_message_is_in_the_record(tmp_path: Path) -> None:
    """In no form: as text, or as the bytes of a frame, whole or damaged."""
    text = "μυστικό 73"
    secret = text.encode()
    header = SessionHeader(FrameType.RECORD_SINGLE, 0x3A7C51E2, 5, False, False)
    bodies = {
        FrameType.RECORD_SINGLE: RecordSingle(1, 7, secret),
        FrameType.RECORD_FRAGMENT: RecordFragment(1, 7, 0, 2, secret),
        FrameType.DATAGRAM: Datagram(1, secret),
    }
    frames = [encode_frame(Frame(replace(header, type=t), b)) for t, b in bodies.items()]
    assert all(secret in f for f in frames)
    record, bus = Record(tmp_path / "x.record.jsonl", "SV1TEU"), EventBus()
    bus.listeners.append(record.event)
    record.sent(tuple(frames), True, 14_113_000)
    for f in frames:
        record.heard(f, 0, 5.0)
        record.heard(f[:-1] + bytes([f[-1] ^ 1]), 0, 5.0)
    bus.publish("message.received", {"uid": "01", "from": "QD1ABC", "text": text})
    record.close()
    kept = (tmp_path / "x.record.jsonl").read_text(encoding="utf-8")
    assert text not in kept and secret.hex() not in kept.lower()
    assert [line["what"].split()[0] for line in lines(tmp_path / "x.record.jsonl")[2:-1:2]] == [
        "RECORD_SINGLE",
        "RECORD_FRAGMENT",
        "DATAGRAM",
    ]


def test_a_record_that_cannot_be_written_is_given_up(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = Record(tmp_path / "x.record.jsonl", "SV1TEU")
    logger = logging.getLogger(LOGGER)
    monkeypatch.setattr(logger, "propagate", False)
    monkeypatch.setattr(logger, "handlers", [caplog.handler])  # and what others left there

    def full(line: str) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(record.stream, "write", full, raising=False)
    try:
        for _ in range(3):
            record.heard(b"x", 0, None)  # raises nothing
    finally:
        record.close()
    assert [r.message for r in caplog.records] == [
        "the station's record cannot be written any more"
    ]


def test_the_record_stays_within_its_size(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "MAX_BYTES", 2_000)
    monkeypatch.setattr(module, "BACKUPS", 2)
    record = Record(tmp_path / "x.record.jsonl", "SV1TEU")
    for _ in range(200):
        record.heard(bytes(40), 0, 1.0)
    record.close()
    parts = sorted(tmp_path.glob("x.record.jsonl*"))
    assert len(parts) == 3 and all(p.stat().st_size <= 2_000 for p in parts)


def station(tmp_path: Path) -> Path:
    path = tmp_path / "station.toml"
    path.write_text(
        '[station]\ncallsign = "SV1TEU/P"\n[radio]\nkind = "sim"\n[store]\npath = "g.sqlite3"\n'
        '[log]\npath = "g.log"\n[api]\ntls_cert = "c.pem"\ntls_key = "k.pem"\n',
        encoding="utf-8",
    )
    return path


def test_the_report_has_the_record_and_no_secret(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(report, "about", lambda c, h: "about\n")
    path = station(tmp_path)
    for name in ("g.record.jsonl", "g.record.jsonl.1", "g.log", "k.pem", "c.pem", "g.sqlite3", "g"):
        (tmp_path / name).write_text(name, encoding="utf-8")
    assert report.main([str(path)]) == 0
    printed = capsys.readouterr()
    made = Path(printed.out.strip())
    assert made.parent == tmp_path and made.name.startswith("pyrsos-report-SV1TEU-P-")
    with zipfile.ZipFile(made) as z:
        assert sorted(z.namelist()) == [
            "about.txt",
            "g.log",
            "g.record.jsonl",
            "g.record.jsonl.1",
            "station.toml",
        ]
    assert "No text of a message and no token is in it." in printed.err


def test_a_log_named_like_the_store_does_not_bring_it_along(tmp_path: Path) -> None:
    for name in ("g", "g.1", "g.12", "g.sqlite3", "g.sqlite3-wal", "g.record.jsonl"):
        (tmp_path / name).write_text(name, encoding="utf-8")
    config = load_config(station(tmp_path))
    config = replace(config, log=replace(config.log, path=tmp_path / "g"))
    packed = [p.name for p in report.files(config)]
    assert packed == ["g.record.jsonl", "g", "g.1", "g.12"]


def test_what_the_station_runs_on(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = load_config(station(tmp_path))
    assert "level" not in report.about(config, lambda: "4.6.2")  # it has no store yet
    with Store(config.store_path) as store:
        store.set_working_frequency(14_113_000, "PKTUSB")
        store.set_levels(10, None)
    told = report.about(config, lambda: "4.6.2")
    for line in (
        "station: SV1TEU/P",
        "Hamlib: 4.6.2",
        "frequency: 14113000 Hz, PKTUSB",
        "transmit level: 10 percent",
        "receive level: set by the gateway",
    ):
        assert line in told
    assert report.main([str(tmp_path / "none.toml")]) == 1
    assert capsys.readouterr().err.startswith("report: ")


def test_a_store_that_cannot_be_read_is_said_in_the_report(tmp_path: Path) -> None:
    """The report is made all the same: the store may be what it is about."""
    path = station(tmp_path)
    (tmp_path / "g.sqlite3").write_bytes(b"not a database" * 100)
    assert "store: cannot open the store" in report.about(load_config(path), lambda: "4.6.2")


def test_a_report_that_fails_leaves_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fails(config: Any, hamlib: Any) -> str:
        raise OSError("no space left")

    monkeypatch.setattr(report, "about", fails)
    assert report.main([str(station(tmp_path))]) == 1
    assert not list(tmp_path.glob("*.zip"))


def test_a_report_that_breaks_off_leaves_no_part_of_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def files(config: Any) -> Any:
        yield tmp_path / "gone.log"  # a log that was rolled over meanwhile

    monkeypatch.setattr(report, "about", lambda c, h: "about\n")
    monkeypatch.setattr(report, "files", files)
    assert report.main([str(station(tmp_path))]) == 1
    assert not list(tmp_path.glob("*.zip"))


def test_reports_of_one_second_each_have_a_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(report, "about", lambda c, h: "about\n")
    monkeypatch.setattr(report.SystemClock, "utc_s", lambda self: 1_800_000_000)
    config = load_config(station(tmp_path))
    names = [report.write(config, tmp_path).name for _ in range(3)]
    assert len(set(names)) == 3 and all(name.endswith(".zip") for name in names)
