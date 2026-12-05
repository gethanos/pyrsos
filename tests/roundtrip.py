# SPDX-License-Identifier: AGPL-3.0-or-later
"""The round trip a decoded frame must make (decision 0081).

A frame the decoder accepts encodes back to the same bytes, with one exception:
a frame carrying profile ID 0x0000, which spec 5.8 reserves as invalid. It still
decodes, so the session layer can refuse it (decision 0009), but a station never
sends it, so encoding it raises.
"""

from __future__ import annotations

import dataclasses

import pytest

from pyrsos.codec import Frame, ProfileRef, encode_frame


def carries_profile_0(item: object) -> bool:
    """Whether ``item``, a frame or anything inside one, names profile 0x0000."""
    if isinstance(item, ProfileRef):
        return item.profile_id == 0
    if isinstance(item, tuple | list):
        return any(carries_profile_0(x) for x in item)
    if dataclasses.is_dataclass(item) and not isinstance(item, type):
        return any(carries_profile_0(getattr(item, f.name)) for f in dataclasses.fields(item))
    return False


def assert_round_trip(frame: Frame, data: bytes) -> None:
    """``frame``, decoded from ``data``, encodes back to ``data``; or, carrying
    profile 0, refuses to encode at all."""
    if carries_profile_0(frame):
        with pytest.raises(ValueError, match="0x0000"):
            encode_frame(frame)
    else:
        assert encode_frame(frame) == data
