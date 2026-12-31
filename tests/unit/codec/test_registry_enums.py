# SPDX-License-Identifier: AGPL-3.0-or-later
"""Registry enums and wire constants match the specification text (T1.1)."""

import enum
import re
import tomllib

import pytest

from pyrsos.codec import constants as c
from pyrsos.codec.registry import (
    AppProfileId,
    Capability,
    ChannelCloseReason,
    ChannelStatus,
    DisconnectReason,
    Envelope,
    ErrorCode,
    FrameType,
    LinkProfileId,
    ProfileClass,
    QsyRejectReason,
    RecordRejectReason,
    RecordStatus,
    ResumeCause,
    ResumeStatus,
    SessionRejectReason,
    StationStatus,
    TlvType,
)
from tests.spec_text import ROOT, section, table


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def assert_matches(members: type[enum.IntEnum], spec_rows: dict[int, str]) -> None:
    """Same values, and every word of each member name appears in the spec's meaning."""
    assert {m.value for m in members} == set(spec_rows), members.__name__
    for m in members:
        name_words = set(m.name.lower().split("_"))
        assert name_words <= words(spec_rows[m.value]), (m, spec_rows[m.value])


def enumeration(text: str) -> dict[int, str]:
    """'0 normal, 1 operator request, 2 link failure' -> {0: 'normal', ...}."""
    pairs = re.findall(r"\b(\d+) ([A-Za-z][A-Za-z ]*?)(?=,|\)|\.|$)", text)
    return {int(n): meaning for n, meaning in pairs}


def coded(rows: list[dict[str, str]], code: str, meaning: str) -> dict[int, str]:
    out = {}
    for r in rows:
        if re.fullmatch(r"(0x)?[0-9A-F]+", r[code]):
            out[int(r[code], 0) if r[code].startswith("0x") else int(r[code])] = r[meaning]
    return out


def unescape(cell: str) -> str:
    return cell.replace("\\_", "_")


# --- frame types and envelopes (5.5) -------------------------------------------


def test_frame_types_match_5_5(spec: str) -> None:
    rows: dict[int, tuple[str, str]] = {}
    for r in table(spec, "5.5 Frame types"):
        names = [n.strip() for n in unescape(r["Type"]).split(",")]
        value = r["Value"]
        if names[0] in ("Invalid", "Reserved", "Experimental"):
            continue
        lo = int(value.split("-")[0], 16)
        for offset, name in enumerate(names):
            rows[lo + offset] = (name, r["Envelope"].lower())
    assert {t.value: (t.name, t.envelope.value) for t in FrameType} == rows


def test_type_ranges_and_qsy_flag() -> None:
    for t in FrameType:
        in_discovery = c.DISCOVERY_TYPE_MIN <= t <= c.DISCOVERY_TYPE_MAX
        assert (t.envelope is Envelope.DISCOVERY) == in_discovery
        assert t.is_qsy == t.name.startswith("QSY_")
        assert t < c.EXPERIMENTAL_TYPE_MIN


# --- capabilities, TLVs, errors (5.6, 5.7, 5.9) --------------------------------


def test_capability_bits_match_5_6(spec: str) -> None:
    rows = table(spec, "5.6 Transport capability bits")
    bits = {1 << int(r["Bit"]): r["Capability"] for r in rows if r["Bit"].isdigit()}
    assert {cap.value for cap in Capability} == set(bits)
    for cap in Capability:
        assert cap.name and set(cap.name.lower().split("_")) <= words(bits[cap.value]), cap


def test_tlv_types_match_5_7(spec: str) -> None:
    assert_matches(TlvType, coded(table(spec, "5.7 TLV extensions"), "Base", "Name"))


def test_error_codes_match_5_9(spec: str) -> None:
    assert_matches(ErrorCode, coded(table(spec, "5.9 Error codes"), "Code", "Meaning"))


# --- discovery and session setup (6.1, 6.5) ------------------------------------


def test_station_status_matches_6_1(spec: str) -> None:
    field = next(r["Field"] for r in table(spec, "6.1 BEACON") if r["Field"].startswith("Station"))
    assert_matches(StationStatus, enumeration(field))


def test_session_reject_reasons_match_6_5(spec: str) -> None:
    assert_matches(SessionRejectReason, coded(table(spec, "6.5 SESSION", 1), "Reason", "Meaning"))


# --- channels and records (7.1, 7.4) -------------------------------------------


def test_channel_status_matches_7_1(spec: str) -> None:
    assert_matches(ChannelStatus, coded(table(spec, "7.1 Channels", 1), "Status", "Meaning"))


def test_channel_close_reasons_match_7_1(spec: str) -> None:
    text = section(spec, "7.1 Channels")
    reasons = re.search(r"reason \(1: ([^)]*)\)", text)
    assert reasons
    assert_matches(ChannelCloseReason, enumeration(reasons.group(1)))


def test_record_status_matches_7_4(spec: str) -> None:
    rows = {int(r["Status"]): r["Name"] for r in table(spec, "7.4 RECORD", 1)}
    assert {s.value: s.name for s in RecordStatus} == rows


def test_record_reject_reasons_match_7_4(spec: str) -> None:
    assert_matches(RecordRejectReason, coded(table(spec, "7.4 RECORD", 2), "Reason", "Meaning"))
    assert [r for r in RecordRejectReason if r.retryable] == [
        RecordRejectReason.RESOURCES_EXHAUSTED
    ]


# --- recovery, disconnect, QSY (8.3, 8.5, 12.2) --------------------------------


def test_resume_cause_and_status_match_8_3(spec: str) -> None:
    rows = {r["Frame"]: r["Fields"] for r in table(spec, "8.3 Recovery")}
    cause = re.search(r"cause \(1: ([^)]*)\)", rows["RESUME (0x05)"])
    status = re.search(r"status \(1: ([^)]*)\)", rows["RESUME\\_ACK (0x06)"])
    assert cause and status
    assert_matches(ResumeCause, enumeration(cause.group(1)))
    assert_matches(ResumeStatus, enumeration(status.group(1)))


def test_disconnect_reasons_match_8_5(spec: str) -> None:
    m = re.search(r"Reasons: ([^.]*)\.", section(spec, "8.5 DISCONNECT"))
    assert m
    assert_matches(DisconnectReason, enumeration(m.group(1)))


def test_qsy_reject_reasons_match_12_2(spec: str) -> None:
    m = re.search(r"Reject reasons: ([^.]*)\.", section(spec, "12.2 Frames"))
    assert m
    assert_matches(QsyRejectReason, enumeration(m.group(1)))


# --- profile registries (5.8, docs/registry) -----------------------------------


@pytest.mark.parametrize(
    ("profile_id", "cls"),
    [
        (0x0000, ProfileClass.INVALID),
        (0x0001, ProfileClass.INTEROPERABLE),
        (0x00FF, ProfileClass.INTEROPERABLE),
        (0x0100, ProfileClass.REGISTERED),
        (0x7FFF, ProfileClass.REGISTERED),
        (0x8000, ProfileClass.EXPERIMENTAL),
        (0xFFFF, ProfileClass.EXPERIMENTAL),
    ],
)
def test_profile_class_boundaries(profile_id: int, cls: ProfileClass) -> None:
    assert ProfileClass.of(profile_id) is cls


@pytest.mark.parametrize("bad", [-1, 0x10000])
def test_profile_class_rejects_out_of_range(bad: int) -> None:
    with pytest.raises(ValueError):
        ProfileClass.of(bad)


@pytest.mark.parametrize(
    ("ids", "toml"), [(LinkProfileId, "link-profiles.toml"), (AppProfileId, "app-profiles.toml")]
)
def test_profile_id_enums_match_registry_files(ids: type[enum.IntEnum], toml: str) -> None:
    data = tomllib.loads((ROOT / "docs" / "registry" / toml).read_text(encoding="utf-8"))
    entries = {p["id"]: p for p in data["profile"]}
    assert {m.value: m.name for m in ids} == {
        i: re.sub(r"\W", "_", p["name"]).upper() for i, p in entries.items()
    }
    for m in ids:
        assert ProfileClass.of(m.value).value == entries[m.value]["range"]


# --- wire constants -------------------------------------------------------------


def test_envelope_overheads_match_5_1_and_5_2(spec: str) -> None:
    assert f"Overhead is `{c.DISCOVERY_OVERHEAD} + source_length" in section(spec, "5.1 Discovery")
    assert f"Overhead is {c.SESSION_OVERHEAD} bytes" in section(spec, "5.2 Session envelope")
    sizes = [r["Size"] for r in table(spec, "5.2 Session envelope")]
    assert sum(int(s) for s in sizes if s.isdigit()) == c.SESSION_OVERHEAD


def test_crc_parameters_match_4_3(spec: str) -> None:
    rows = {r["Parameter"]: r["Value"] for r in table(spec, "4.3 CRC-32C")}
    assert rows["Reflected polynomial"] == f"`0x{c.CRC32C_POLY_REFLECTED:08X}`"
    assert rows["Initial value"] == f"`0x{c.CRC32C_INIT:08X}`"
    assert rows["Final XOR"] == f"`0x{c.CRC32C_XOROUT:08X}`"
    assert rows["Check value of ASCII `123456789`"] == f"`0x{c.CRC32C_CHECK:08X}`"


def test_limits_quoted_in_spec(spec: str) -> None:
    assert f"{c.ANTI_REPLAY_WINDOW_MIN} to {c.ANTI_REPLAY_WINDOW_MAX}" in section(spec, "4.4")
    assert f"1 to {c.CALLSIGN_MAX_LEN} characters" in section(spec, "4.1 Callsigns")
    assert f"(minimum {c.MTU_MIN} bytes)" in section(spec, "11.1 Framing")
    ack = {r["Field"]: r["Size"] for r in table(spec, "7.4 RECORD")}
    assert f"Entry count (1-{c.RECORD_ACK_MAX_ENTRIES})" in ack
    assert f"bitmap length (1-{c.RECORD_ACK_BITMAP_MAX_LEN})" in section(spec, "7.4 RECORD")
    assert f"1 to MTU - {c.DATAGRAM_OVERHEAD} bytes" in section(spec, "7.8 DATAGRAM")
    assert f"Link offer count (1-{c.MAX_LINK_OFFERS})" in section(spec, "6.3 SESSION")
    assert f"Channel count (0-{c.MAX_SETUP_CHANNELS})" in section(spec, "6.3 SESSION")
    assert f"candidate count (1, 1-{c.QSY_MAX_CANDIDATES})" in section(spec, "12.2 Frames")
    assert f"`0x{c.SNR_UNKNOWN:02X}` = unknown" in section(spec, "8.1 LINK")
