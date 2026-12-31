# SPDX-License-Identifier: AGPL-3.0-or-later
"""The station's record: what it sent, heard and did, for finding out later what became
of a contact (decision 0147).

One file beside the store, JSON Lines, one object per line, each with its UTC time and
its ``kind``: ``start``, ``log`` (a line of the log), ``event`` (one of the event stream),
``sent`` (the frames of a burst given to the modem) and ``heard`` (a received frame, with
the modem's mode and signal-to-noise ratio). It is made to be sent to whoever looks for a
fault, so it never has the text of a message. The oldest part goes when the file has
reached its size.

Nothing here can stop the station: a record that cannot be written is given up."""

from __future__ import annotations

import json
import logging
import logging.handlers
import platform
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pyrsos.codec.frames import Datagram, RecordFragment, RecordSingle, decode_frame
from pyrsos.codec.interface import DecodeContext, DecodeError, DiscoveryHeader
from pyrsos.codec.registry import FrameType
from pyrsos.gateway.events import Event
from pyrsos.gateway.logs import LOGGER, JsonFormatter, build_info

SUFFIX = ".record.jsonl"
WITHOUT_CONTENT = frozenset(FrameType) - {
    FrameType.RECORD_SINGLE,
    FrameType.RECORD_FRAGMENT,
    FrameType.DATAGRAM,
}  # of these the bytes are kept
MAX_BYTES, BACKUPS = 5 * 1024 * 1024, 4  # 25 MB at most


def record_path(store: Path) -> Path:
    """Beside the store, and named after it."""
    return store.with_name(store.stem + SUFFIX)


def told_of(frame: bytes) -> dict[str, Any]:
    """What the record says of a frame: what it is, from whom to whom where it says so, its
    size, and its bytes if it carries nothing of an application. Of a record or a
    datagram it says which one and which part, and of a frame that is not valid only why:
    what people write to each other is never in it."""
    told: dict[str, Any] = {"size": len(frame)}
    try:
        whole = decode_frame(frame, DecodeContext(len(frame), len(frame)))
    except DecodeError as e:
        return {"what": f"not valid ({e.rule})", **told}
    header, body = whole.header, whole.body
    name = FrameType(header.type).name
    if isinstance(header, DiscoveryHeader):
        told = {"what": f"{name} {header.source} to {header.destination or 'all'}", **told}
    else:
        number = f"session {header.session_id:08x} number {header.sequence}"
        told = {"what": f"{name} {number}", **told}
    if isinstance(body, RecordSingle | RecordFragment):
        told |= {"channel": body.channel, "record": body.record_id}
        if isinstance(body, RecordFragment):
            told |= {"part": body.index + 1, "of": body.count}
    elif isinstance(body, Datagram):
        told["channel"] = body.channel
    elif header.type in WITHOUT_CONTENT:
        told["bytes"] = frame.hex()
    return told


class Record(logging.handlers.RotatingFileHandler):
    """Also a handler of the gateway's logger, whose lines it keeps among the others."""

    def __init__(self, path: Path, callsign: str) -> None:
        super().__init__(path, maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8")
        self.setFormatter(JsonFormatter())
        self._given_up = False
        version, commit = build_info()
        system = {"python": platform.python_version(), "system": platform.platform()}
        self.add("start", callsign=callsign, version=version, commit=commit, **system)

    def add(self, kind: str, **fields: Any) -> None:
        line = logging.makeLogRecord({"msg": "", "fields": {"kind": kind, **fields}})
        self.handle(line)

    def format(self, record: logging.LogRecord) -> str:
        entry = json.loads(super().format(record))
        if "kind" in entry:
            entry = {k: v for k, v in entry.items() if k not in ("level", "logger", "message")}
        else:
            entry["kind"] = "log"
        return json.dumps(entry, ensure_ascii=False)

    def emit(self, record: logging.LogRecord) -> None:
        if not self._given_up:
            super().emit(record)

    def handleError(self, record: logging.LogRecord) -> None:
        """A full disk, for example: said once, and no more is written."""
        self._given_up = True
        logging.getLogger(LOGGER).error("the station's record cannot be written any more")

    # ------------------------------------------------------------ what it is told

    def event(self, event: Event) -> None:
        data = {
            k: v for k, v in event.data.items() if k not in ("text", "key")
        }  # an app names its key
        self.add("event", type=event.type, data=data)

    def sent(self, frames: Sequence[bytes], robust: bool, dial_hz: int) -> None:
        told = [told_of(f) for f in frames]
        self.add("sent", robust=robust, dial_hz=dial_hz, frames=told)

    def heard(self, frame: bytes, mode: int, snr_db: float | None) -> None:
        snr = None if snr_db is None else round(snr_db, 1)
        self.add("heard", mode=mode, snr_db=snr, **told_of(frame))


__all__ = ["Record", "record_path", "told_of"]
