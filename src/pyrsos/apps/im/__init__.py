# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pyrsos-IM, the first application profile (spec 10; Guide 5)."""

from pyrsos.apps.im.codec import (
    MAX_TEXT_DEFAULT,
    MAX_TEXT_LIMIT,
    MAX_TEXT_PARAM,
    ImRecordError,
    ImReject,
    ImType,
    Message,
    decode_record,
    encode_message,
    max_text_param,
    new_uid,
    peer_max_text,
)
from pyrsos.apps.im.inbox import Inbox, InboxStore, InboxUnavailable, Received

__all__ = [
    "Inbox",
    "InboxStore",
    "InboxUnavailable",
    "Received",
    "MAX_TEXT_DEFAULT",
    "MAX_TEXT_LIMIT",
    "MAX_TEXT_PARAM",
    "ImRecordError",
    "ImReject",
    "ImType",
    "Message",
    "decode_record",
    "encode_message",
    "max_text_param",
    "new_uid",
    "peer_max_text",
]
