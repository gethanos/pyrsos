# SPDX-License-Identifier: AGPL-3.0-or-later
"""The radio's serial port on macOS (decision 0182): found in device trees written as
``ioreg`` lists them, and, on a Mac, in its own."""

import os
import plistlib
import subprocess
import sys
from typing import Any

import pytest

from pyrsos.gateway.radio import mac
from pyrsos.gateway.radio.discovery import discover, pair
from pyrsos.gateway.radio.profiles import load_profiles

on_a_mac = pytest.mark.skipif(sys.platform != "darwin", reason="it asks macOS")


def device(
    location: int, vendor: int, product: int, *below: dict[str, Any], **texts: str
) -> dict[str, Any]:
    names = {"serial": "USB Serial Number", "name": "USB Product Name", "maker": "USB Vendor Name"}
    return {
        "IOObjectClass": "IOUSBHostDevice",
        "locationID": location,
        "idVendor": vendor,
        "idProduct": product,
        **{names[key]: text for key, text in texts.items()},
        "IORegistryEntryChildren": list(below),
    }


def interface(number: int, *below: dict[str, Any]) -> dict[str, Any]:
    """It repeats the numbers of its device."""
    return {
        "IOObjectClass": "IOUSBHostInterface",
        "bInterfaceNumber": number,
        "locationID": 1,
        "idVendor": 1,
        "idProduct": 1,
        "IORegistryEntryChildren": list(below),
    }


def port(name: str) -> dict[str, Any]:
    client = {
        "IOObjectClass": "IOSerialBSDClient",
        "IOCalloutDevice": f"/dev/cu.{name}",
        "IODialinDevice": f"/dev/tty.{name}",
    }
    return {"IOObjectClass": "AppleUSBSerial", "IORegistryEntryChildren": [client]}


def test_the_place_in_the_usb_tree() -> None:
    assert mac.position(0x14230000) == "14-2.3"
    assert mac.position(0x01100000) == "1-1"
    assert mac.position(0x14A21000) == "14-10.2.1"


def test_a_radio_with_a_hub_inside_is_found_and_suggested() -> None:
    bridge = device(
        0x14210000,
        0x10C4,
        0xEA60,
        interface(0, port("usbserial-02038316")),
        serial="IC-7300 02038316",
        name="CP2102 USB to UART Bridge Controller",
    )
    hub = device(0x14200000, 0x0451, 0x2046, interface(0), bridge)
    ports = mac.serial_ports_among([hub, bridge])  # listed below its hub and by itself
    assert len(ports) == 1
    found = ports[0]
    assert found.id == found.device == "/dev/cu.usbserial-02038316" and found.stable
    assert (found.name, found.interface) == ("IC-7300 02038316", 0)
    assert (found.usb.path, found.usb.hub) == ("14-2.1", "14-2")
    assert (found.usb.vendor, found.usb.product) == ("10c4", "ea60")
    radios = pair(ports, (), load_profiles())
    assert [r.models[0] for r in radios] == ["icom-ic7300"] and radios[0].audio is None


def test_two_ports_of_one_device_and_a_cable_without_a_serial_number() -> None:
    both = device(
        0x01100000,
        0x10C4,
        0xEA70,
        interface(0, port("SLAB_USBtoUART")),
        interface(1, port("SLAB_USBtoUART2")),
        serial="01A2B3C4",
    )
    cable = device(0x01230000, 0x1A86, 0x7523, interface(0, port("usbserial-1230")), name="USB")
    ports = mac.serial_ports_among([both, cable])
    assert [(p.device, p.interface, p.name) for p in ports] == [
        ("/dev/cu.SLAB_USBtoUART", 0, "01A2B3C4"),
        ("/dev/cu.SLAB_USBtoUART2", 1, "01A2B3C4"),
        ("/dev/cu.usbserial-1230", 0, "USB"),
    ]
    assert ports[2].usb.serial is None


def test_what_is_no_serial_port_is_left_out() -> None:
    keyboard = device(0x01100000, 0x05AC, 0x0250, interface(0), name="Keyboard")
    assert mac.serial_ports_among([keyboard, port("Bluetooth-Incoming-Port")]) == ()


def test_the_answer_of_the_system_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = [
        plistlib.dumps([device(0x01100000, 0x1A86, 0x7523, interface(0, port("usbserial-110")))]),
        b"",  # no USB device at all
        b"not a list",
    ]

    def asked(*_: Any, **__: Any) -> Any:
        return subprocess.CompletedProcess((), 0, answers.pop(0))

    monkeypatch.setattr(mac.subprocess, "run", asked)
    assert [p.device for p in mac.serial_ports()] == ["/dev/cu.usbserial-110"]
    assert mac.serial_ports() == ()
    with pytest.raises(OSError, match="cannot be read"):
        mac.serial_ports()


@on_a_mac
def test_a_mac_answers() -> None:
    found = discover(load_profiles())
    assert all(p.device.startswith("/dev/cu.") for p in found.serial) and found.audio == ()


@on_a_mac
def test_a_mac_names_who_holds_a_port() -> None:
    master, slave = os.openpty()
    path = os.ttyname(slave)
    try:
        assert mac.holder_of(path) is None  # this process does not count
        code = "import sys; f = open(sys.argv[1]); print('held', flush=True); sys.stdin.read()"
        other = subprocess.Popen(
            [sys.executable, "-c", code, path],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        assert other.stdout is not None and other.stdout.readline() == b"held\n"
        assert str(mac.holder_of(path)).endswith(f"(PID {other.pid})")
        other.communicate(b"")
        assert mac.holder_of(path) is None
    finally:
        os.close(master)
        os.close(slave)
