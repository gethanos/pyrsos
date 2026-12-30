# SPDX-License-Identifier: AGPL-3.0-or-later
"""The box an app runs in (decision 0168): its page as the gateway serves it, with the
policy that a browser enforces on it.

The page runs in a sandboxed frame, with an origin of its own that is no address. The policy
allows its scripts by their hash, its styles, and pictures inside the file, and no connection
to anywhere. It does not stop WebRTC, so a line at the start of each script takes that away.
The hash is that of the script with the line. So whatever a browser takes for a script, it runs
it only with the line in front, also where it reads the page otherwise than ``boxed`` does.
"""

from __future__ import annotations

import base64
import hashlib
import re

NO_WEBRTC = (
    "for(const k of ['RTCPeerConnection','webkitRTCPeerConnection','mozRTCPeerConnection'])"
    "{try{delete self[k]}catch(e){}}"
)
_START = re.compile(r"<!--|<script(?=[\s/>])", re.IGNORECASE | re.ASCII)
_END = re.compile(r"</script(?=[\s/>])", re.IGNORECASE | re.ASCII)
_QUOTE_OR_END = re.compile(r"[\"'>]")


def _tag_end(page: str, at: int) -> int:
    """Behind the ``>`` of the tag that is open at ``at``; -1: it has none."""
    while found := _QUOTE_OR_END.search(page, at):
        if found[0] == ">":
            return found.end()
        at = page.find(found[0], found.end()) + 1
        if not at:
            break
    return -1


def boxed(page: str) -> tuple[str, str]:
    """The page of an app with its scripts made ready, and the policy to serve it with."""
    page = page.replace("\r\n", "\n").replace("\r", "\n")  # as a browser reads it, and hashes it
    parts, hashes, at = [], [], 0
    while start := _START.search(page, at):
        if start[0] == "<!--":
            end = page.find("-->", start.end())
            if end < 0:
                break
            parts.append(page[at:end])
            at = end
            continue
        opened = _tag_end(page, start.end())
        closed = _END.search(page, opened) if opened >= 0 else None
        if closed is None:
            break
        script = NO_WEBRTC + page[opened : closed.start()]
        digest = hashlib.sha256(script.encode()).digest()
        hashes.append(f"'sha256-{base64.b64encode(digest).decode()}'")
        # A block of data, such as the one that names the app, does not run: it stays as it is.
        data = "application/json" in page[start.start() : opened]
        parts.append(page[at:opened] + (page[opened : closed.start()] if data else script))
        at = closed.start() + 2  # inside the end tag, so that it is not found again
        parts.append("</")
    parts.append(page[at:])
    policy = (
        "sandbox allow-scripts; default-src 'none'; "
        f"script-src {' '.join(dict.fromkeys(hashes)) or chr(39) + 'none' + chr(39)}; "
        "style-src 'unsafe-inline'; img-src data:; form-action 'none'; base-uri 'none'; "
        "frame-ancestors 'self'"
    )
    return "".join(parts), policy
