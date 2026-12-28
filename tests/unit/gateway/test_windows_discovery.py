# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finding serial ports and sound cards on Windows (decision 0152). The device trees are
written out here as Windows lists them, so that they are read on any computer; the last
tests ask Windows itself, where there is one."""

import sys
from pathlib import Path

import pytest

from pyrsos.gateway.config import load_config
from pyrsos.gateway.devices import DeviceRef
from pyrsos.gateway.radio import discovery
from pyrsos.gateway.radio.discovery import RadioCandidate, discover, pair
from pyrsos.gateway.radio.port import PortError, SerialPort
from pyrsos.gateway.radio.profiles import load_profiles
from pyrsos.gateway.radio.windows import (
    Node,
    nodes,
    position,
    serial_ports_among,
    sound_cards_among,
)
from pyrsos.gateway.station_setup import Choices, set_port, station_toml

ROOT = "PCIROOT(0)#PCI(1400)#USBROOT(0)"
PLAYS, CAPTURES = "{0.0.0.00000000}", "{0.0.1.00000000}"
SYSTEM = "{4d36e97d-e325-11ce-bfc1-08002be10318}"  # every computer has devices of this class
CONTROLLER = Node(
    r"PCI\VEN_8086&DEV_A36D\3&11583659&0&A0", None, "USB xHCI", "PCIROOT(0)#PCI(1400)"
)
ROOT_HUB = Node(r"USB\ROOT_HUB30\4&37DD6B2A&0&0", None, "USB Root Hub", ROOT, None, CONTROLLER)


def usb(ids: str, instance: str, place: str, product: str | None = None, **also: str) -> Node:
    """A USB device in the port ``place``, such as "2.1"."""
    location = ROOT + "".join(f"#USB({p})" for p in place.split("."))
    return Node(
        rf"USB\{ids}\{instance}", product, also.get("name"), location, also.get("port"), ROOT_HUB
    )


def part(device: Node, function: int, **also: str) -> Node:
    """One function of a device that has several."""
    ids = device.id.split("\\")[1]
    name = rf"USB\{ids}&MI_{function:02X}\7&1A2B3C&0&{function:04X}"
    place = f"{device.location}#USBMI({function})"
    return Node(name, None, also.get("name"), place, also.get("port"), device)


def endpoints(card: Node, ways: tuple[str, ...] = (PLAYS, CAPTURES)) -> list[Node]:
    return [
        Node(rf"SWD\MMDEVAPI\{way}.{{8F0E4C5A-0000-4000-8000-{i:012X}}}", parent=card)
        for i, way in enumerate(ways)
    ]


def radios(ports: list[Node], cards: list[Node]) -> tuple[RadioCandidate, ...]:
    return pair(serial_ports_among(ports), sound_cards_among(cards), load_profiles())


@pytest.mark.parametrize(
    ("location", "place"),
    [
        (f"{ROOT}#USB(3)", "1400-3"),
        (f"{ROOT}#USB(3)#USB(1)", "1400-3.1"),
        (f"{ROOT}#USB(3)#USB(1)#USBMI(2)", "1400-3.1"),
        ("PCIROOT(0)#PCI(0801)#PCI(0004)#USBROOT(0)#USB(12)", "0801:0004-12"),
        ("PCIROOT(1)#PCI(1400)#USBROOT(1)#USB(2)", "1:1400:1-2"),
        ("PCIROOT(0)#PCI(1400)#USBROOT(0)", None),
        ("PCIROOT(0)#PCI(1F03)", None),
        ("", None),
    ],
)
def test_the_position_on_usb(location: str, place: str | None) -> None:
    assert position(location) == place


def test_a_radio_with_a_hub_inside() -> None:
    bridge = usb(
        "VID_10C4&PID_EA60", "IC-7300_02038316", "2.1", "CP2102 USB to UART Bridge", port="COM5"
    )
    codec = usb("VID_08BB&PID_2901", "6&1F2E3D4C&0&2", "2.2", "USB Audio CODEC")
    (radio,) = radios([bridge], endpoints(part(codec, 0)))
    (port,) = radio.serial
    assert (port.id, port.name) == (r"USB\VID_10C4&PID_EA60\IC-7300_02038316", "IC-7300_02038316")
    assert (port.device, port.stable, port.interface) == ("COM5", True, None)
    assert (radio.usb.path, radio.usb.hub) == ("1400-2.1", "1400-2")
    assert radio.audio is not None and radio.models == ("icom-ic7300",)
    assert (radio.audio.id, radio.audio.name) == ("usb-1400-2.2", "USB Audio CODEC")
    assert radio.audio.capture and radio.audio.playback


def test_a_radio_that_is_one_device() -> None:
    ic705 = usb("VID_0C26&PID_0036", "IC-705_12001234", "4", "IC-705")
    ports = [part(ic705, 2, port="COM11"), part(ic705, 0, port="COM4")]
    (radio,) = radios(ports, endpoints(part(ic705, 4)))
    assert [(p.device, p.interface) for p in radio.serial] == [("COM4", 0), ("COM11", 2)]
    assert radio.audio is not None and radio.usb.serial == "IC-705_12001234"
    assert radio.models == ("icom-ic705",)


def test_an_interface_without_a_serial_number() -> None:
    """One cable for a CH340 and a sound card, as many interfaces have. Windows names the port
    by where it is plugged in."""
    ch340 = usb("VID_1A86&PID_7523", "7&2C3F1A&0&4", "1.3.4", "USB Serial", port="COM3")
    card = usb("VID_0D8C&PID_0014", "7&2C3F1A&0&1", "1.3.1", "USB PnP Sound Device")
    (radio,) = radios([ch340], endpoints(part(card, 0)))
    (port,) = radio.serial
    assert port.id == r"USB\VID_1A86&PID_7523\7&2C3F1A&0&4" and port.name == "USB Serial"
    assert radio.usb.serial is None and radio.models == ()
    assert radio.audio is not None and radio.audio.name == "USB PnP Sound Device"


def test_two_of_a_kind_are_told_apart_by_their_places() -> None:
    cards = [
        usb("VID_0D8C&PID_0014", f"7&2C3F1A&0&{n}", f"{n}.1", "USB PnP Sound Device")
        for n in (2, 1)
    ]
    ports = [
        usb("VID_1A86&PID_7523", f"7&5D6E7F&0&{n}", f"{n}.2", "USB Serial", port=f"COM{8 + n}")
        for n in (1, 2)
    ]
    found = radios(ports, [e for c in cards for e in endpoints(part(c, 0))])
    assert [(r.serial[0].device, r.audio and r.audio.id) for r in found] == [
        ("COM9", "usb-1400-1.1"),
        ("COM10", "usb-1400-2.1"),
    ]


def test_an_ftdi_port_below_its_usb_device() -> None:
    device = usb("VID_0403&PID_6001", "A50285BI", "3", "FT232R USB UART")
    port = Node(r"FTDIBUS\VID_0403+PID_6001+A50285BIA\0000", port="COM7", parent=device)
    (found,) = serial_ports_among([port])
    assert (found.id, found.name, found.usb.path) == (port.id, "A50285BI", "1400-3")


def test_what_is_not_a_radios_is_left_out() -> None:
    dongle = usb("VID_0A12&PID_0001", "5&123&0&7", "7", "Bluetooth Radio")
    radio = Node(r"BTH\MS_RFCOMM\7&2F3E&0&0", parent=dongle)
    printer = usb("VID_04B8&PID_0005", "ABC", "8", "Printer", port="LPT3")
    board = Node(r"ACPI\PNP0501\1", name="Communications Port", port="COM1")
    ports = [Node(r"BTHENUM\{00001101}\7&AA&0", port="COM6", parent=radio), printer, board]
    assert serial_ports_among(ports) == ()
    laptop = Node(r"HDAUDIO\FUNC_01&VEN_10EC\4&1", name="Realtek Audio")
    headset = Node(r"BTHENUM\DEV_1\8&1", parent=radio)
    assert sound_cards_among(endpoints(laptop) + endpoints(headset)) == ()


def test_a_card_that_only_plays() -> None:
    card = usb("VID_0D8C&PID_0014", "7&1&0&1", "1", "USB PnP Sound Device")
    (found,) = sound_cards_among(endpoints(part(card, 0), (PLAYS,)))
    assert found.playback and not found.capture


def test_a_device_without_a_place_is_still_listed() -> None:
    """A driver may give no location; the port works, and pairs with nothing."""
    port = Node(r"USB\VID_1A86&PID_7523\5&1&0&2", "USB Serial", port="COM3")
    (radio,) = radios([port], [])
    assert radio.usb.path == port.id and radio.usb.hub is None and radio.audio is None


def test_the_station_file_keeps_what_was_found(tmp_path: Path) -> None:
    ic705 = usb("VID_0C26&PID_0036", "IC-705_12001234", "4", "IC-705")
    (port,) = serial_ports_among([part(ic705, 0, port="COM4")])
    (card,) = sound_cards_among(endpoints(part(ic705, 4)))
    choices = Choices("SV1TEU", profile=load_profiles()["icom-ic705"], audio=card)
    assert set_port(choices, port) is None  # nothing to say: its name does not change
    path = tmp_path / "station.toml"
    path.write_text(station_toml(choices, "gateway.sqlite3"), encoding="utf-8")
    config = load_config(path)
    assert config.radio.serial == DeviceRef(port.id, "IC-705_12001234")
    assert config.audio is not None and config.audio.input == DeviceRef("usb-1400-4", "IC-705")


@pytest.mark.skipif(sys.platform != "win32", reason="on Linux it opens one")
def test_no_port_is_opened_on_windows_yet() -> None:
    with pytest.raises(PortError, match="on Windows yet"):
        SerialPort("COM3", 19200).open()


@pytest.mark.skipif(sys.platform != "win32", reason="it asks Windows")
def test_windows_answers() -> None:
    found = nodes(SYSTEM)
    assert found and all("\\" in n.id for n in found)
    assert all(n.name for n in found)
    assert any(n.location and n.location.startswith(("PCIROOT(", "ACPI(")) for n in found)
    for node in found:
        while node.parent is not None:
            node = node.parent
        assert node.id == r"HTREE\ROOT\0"
    assert nodes("{00000000-0000-0000-0000-000000000000}") == []


@pytest.mark.skipif(sys.platform != "win32", reason="it asks Windows")
def test_discovery_asks_windows() -> None:
    assert discovery.supported()
    found = discover(load_profiles())
    assert all(p.device.startswith("COM") for p in found.serial)
    assert all(c.id.startswith("usb-") for c in found.audio)
