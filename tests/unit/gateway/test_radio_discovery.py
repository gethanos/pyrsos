# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finding serial ports and sound cards on Linux and pairing them (Guide 4.1;
decision 0084). The tests build a sysfs tree of files and links in a temporary
directory, laid out as Linux lays out its own."""

import sys
from pathlib import Path

import pytest

from pyrsos.gateway.radio.discovery import (
    SerialPort,
    SoundCard,
    UsbDevice,
    discover,
    pair,
    serial_ports,
    sound_cards,
)
from pyrsos.gateway.radio.profiles import load_profiles

pytestmark = pytest.mark.skipif(
    sys.platform != "linux", reason="discovery reads Linux sysfs; the tree uses symbolic links"
)

BUS = "sys/devices/pci0000:00/0000:00:14.0/usb1"


class Tree:
    """A sysfs tree under a temporary root."""

    def __init__(self, root: Path) -> None:
        self.root = root
        (root / BUS).mkdir(parents=True)
        (root / BUS / "idVendor").write_text("1d6b\n")  # the root hub is a USB device too
        (root / BUS / "idProduct").write_text("0002\n")
        for folder in ("sys/class/tty", "sys/class/sound", "dev/serial/by-id"):
            (root / folder).mkdir(parents=True, exist_ok=True)

    def usb(self, path: str, id_vendor: str, id_product: str, **strings: str) -> Path:
        """A USB device at position ``path`` ("1-2.1"), below its hubs."""
        parts = path.split(".")
        node = self.root / BUS
        for i in range(len(parts)):
            node = node / ".".join(parts[: i + 1])
        node.mkdir(parents=True, exist_ok=True)
        (node / "idVendor").write_text(id_vendor + "\n")
        (node / "idProduct").write_text(id_product + "\n")
        for key, value in strings.items():
            (node / key).write_text(value + "\n")
        return node

    def interface(self, device: Path, number: int) -> Path:
        node = device / f"{device.name}:1.{number}"
        node.mkdir(exist_ok=True)
        (node / "bInterfaceNumber").write_text(f"{number:02x}\n")
        return node

    def tty(self, interface: Path, kernel: str, by_id: str | None = None) -> None:
        node = interface / kernel
        node.mkdir()
        entry = self.root / "sys/class/tty" / kernel
        entry.mkdir()
        (entry / "device").symlink_to(node)
        if by_id is not None:
            (self.root / "dev/serial/by-id" / by_id).symlink_to(f"../../{kernel}")

    def card(self, interface: Path, number: int, alsa_id: str, capture: bool = True) -> None:
        entry = self.root / "sys/class/sound" / f"card{number}"
        entry.mkdir()
        (entry / "device").symlink_to(interface)
        (entry / "id").write_text(alsa_id + "\n")
        (self.root / "sys/class/sound" / f"controlC{number}").mkdir()
        (self.root / "sys/class/sound" / f"pcmC{number}D0p").mkdir()
        if capture:
            (self.root / "sys/class/sound" / f"pcmC{number}D0c").mkdir()

    def ic7300(self, hub: str, serial: str, kernel: str, card: int, alsa_id: str = "CODEC") -> None:
        """A hub inside the radio, a CP2102 bridge and a sound card beside it."""
        self.usb(hub, "0451", "2046")
        bridge = self.usb(
            f"{hub}.1",
            "10c4",
            "ea60",
            serial=serial,
            product="CP2102 USB to UART Bridge Controller",
            manufacturer="Silicon Labs",
        )
        self.tty(
            self.interface(bridge, 0),
            kernel,
            "usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_"
            f"{serial.replace(' ', '_')}-if00-port0",
        )
        codec = self.usb(f"{hub}.2", "08bb", "2901", product="USB Audio CODEC")
        self.card(self.interface(codec, 0), card, alsa_id)

    def ic705(self, path: str, serial: str, ttys: tuple[str, str], card: int) -> None:
        """One composite device: two serial ports and a sound card."""
        radio = self.usb(path, "0c26", "0036", serial=serial, product="IC-705")
        for number, kernel in zip((0, 2), ttys, strict=True):
            self.tty(
                self.interface(radio, number),
                kernel,
                f"usb-Icom_Inc._IC-705_IC-705_{serial}-if{number:02d}",
            )
        self.card(self.interface(radio, 4), card, "IC705")


@pytest.fixture
def tree(tmp_path: Path) -> Tree:
    return Tree(tmp_path)


def test_an_ic7300_is_found_paired_and_suggested(tree: Tree) -> None:
    tree.ic7300("1-2", "IC-7300 02038316", "ttyUSB0", 1)
    found = discover(load_profiles(), tree.root)
    (port,) = found.serial
    assert port.id == (
        "/dev/serial/by-id/"
        "usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_IC-7300_02038316-if00-port0"
    )
    assert (port.name, port.device, port.interface, port.stable) == (
        "IC-7300 02038316",
        "/dev/ttyUSB0",
        0,
        True,
    )
    (card,) = found.audio
    assert (card.id, card.name, card.number, card.capture, card.playback) == (
        "usb-1-2.2",
        "CODEC",
        1,
        True,
        True,
    )
    (radio,) = found.radios
    assert radio.serial == (port,) and radio.audio == card
    assert radio.models == ("icom-ic7300",)


def test_an_ic705_is_one_device_with_two_ports_and_its_card(tree: Tree) -> None:
    tree.ic705("1-3", "12001234", ("ttyACM0", "ttyACM1"), 2)
    found = discover(load_profiles(), tree.root)
    (radio,) = found.radios
    assert [p.interface for p in radio.serial] == [0, 2]
    assert [p.device for p in radio.serial] == ["/dev/ttyACM0", "/dev/ttyACM1"]
    assert radio.audio is not None and radio.audio.id == "usb-1-3"
    assert radio.models == ("icom-ic705",)


def test_two_radios_of_one_model_stay_apart(tree: Tree) -> None:
    # Their sound cards carry no serial number; the USB position tells them apart.
    tree.ic7300("1-2", "IC-7300 02038316", "ttyUSB0", 1)
    tree.ic7300("1-4", "IC-7300 02040001", "ttyUSB1", 2, alsa_id="CODEC_1")
    radios = discover(load_profiles(), tree.root).radios
    assert [(r.usb.serial, r.audio and r.audio.id) for r in radios] == [
        ("IC-7300 02038316", "usb-1-2.2"),
        ("IC-7300 02040001", "usb-1-4.2"),
    ]


def test_a_radio_behind_an_external_hub_keeps_its_own_card(tree: Tree) -> None:
    tree.usb("1-1", "05e3", "0610")  # an external hub with a webcam on it
    webcam = tree.usb("1-1.4", "046d", "0825", product="Webcam C270")
    tree.card(tree.interface(webcam, 2), 3, "U0x46d0x825")
    tree.ic7300("1-1.2", "IC-7300 02038316", "ttyUSB0", 1)
    (radio,) = discover(load_profiles(), tree.root).radios
    assert radio.audio is not None and radio.audio.id == "usb-1-1.2.2"


def test_a_card_two_radios_could_claim_is_paired_with_neither(tree: Tree) -> None:
    tree.usb("1-1", "05e3", "0610")
    for path, kernel in (("1-1.1", "ttyUSB0"), ("1-1.2", "ttyUSB1")):
        bridge = tree.usb(path, "10c4", "ea60", product="CP2102 USB to UART Bridge Controller")
        tree.tty(tree.interface(bridge, 0), kernel)
    codec = tree.usb("1-1.3", "08bb", "2902", product="USB Audio CODEC")
    tree.card(tree.interface(codec, 0), 1, "CODEC")
    radios = discover(load_profiles(), tree.root).radios
    assert len(radios) == 2 and all(r.audio is None for r in radios)


def test_a_card_on_a_root_port_is_not_guessed(tree: Tree) -> None:
    # Every device on the bus shares the root hub: that says nothing.
    bridge = tree.usb("1-1", "10c4", "ea60", serial="IC-7300 02038316")
    tree.tty(tree.interface(bridge, 0), "ttyUSB0")
    codec = tree.usb("1-2", "08bb", "2901", product="USB Audio CODEC")
    tree.card(tree.interface(codec, 0), 1, "CODEC")
    (radio,) = discover(load_profiles(), tree.root).radios
    assert radio.audio is None
    assert radio.models == ("icom-ic7300",)


def test_a_port_without_a_by_id_link_is_listed_as_unstable(tree: Tree) -> None:
    bridge = tree.usb("1-1", "1a86", "7523", product="USB Serial")
    tree.tty(tree.interface(bridge, 0), "ttyUSB0")
    (port,) = serial_ports(tree.root)
    assert (port.id, port.name, port.stable) == ("/dev/ttyUSB0", "USB Serial", False)


def test_non_usb_and_virtual_devices_are_left_out(tree: Tree) -> None:
    platform = tree.root / "sys/devices/platform/serial8250/tty/ttyS0"
    platform.mkdir(parents=True)
    (tree.root / "sys/class/tty/ttyS0").mkdir()
    (tree.root / "sys/class/tty/ttyS0/device").symlink_to(platform)
    (tree.root / "sys/class/tty/tty1").mkdir()  # a virtual terminal: no device
    onboard = tree.root / "sys/devices/pci0000:00/0000:00:1f.3/sound/card0"
    onboard.mkdir(parents=True)
    (tree.root / "sys/class/sound/card0").mkdir()
    (tree.root / "sys/class/sound/card0/device").symlink_to(onboard)
    (tree.root / "sys/class/sound/card0/id").write_text("PCH\n")
    assert serial_ports(tree.root) == ()
    assert sound_cards(tree.root) == ()


def test_a_playback_only_card_says_so(tree: Tree) -> None:
    dac = tree.usb("1-1", "262a", "1048", product="USB DAC")
    tree.card(tree.interface(dac, 0), 4, "DAC", capture=False)
    (card,) = sound_cards(tree.root)
    assert (card.capture, card.playback) == (False, True)


def test_a_machine_without_sysfs_finds_nothing(tmp_path: Path) -> None:
    found = discover(load_profiles(), tmp_path)
    assert (found.serial, found.audio, found.radios) == ((), (), ())


def test_pairing_prefers_the_card_on_the_same_device() -> None:
    radio = UsbDevice("1-1.1", "0c26", "0036", "12001234")
    port = SerialPort("/dev/serial/by-id/x", "12001234", "/dev/ttyACM0", radio, 0, True)
    own = SoundCard("usb-1-1.1", "IC705", 1, radio, True, True)
    beside = SoundCard("usb-1-1.2", "CODEC", 2, UsbDevice("1-1.2", "08bb", "2901"), True, True)
    (found,) = pair([port], [beside, own], load_profiles())
    assert found.audio == own


def test_a_radio_through_an_external_interface_pairs_and_leaves_the_model_open(
    tree: Tree,
) -> None:
    # A radio without USB (Xiegu G90, Elecraft KX3) reaches the computer through an
    # interface: a serial bridge and a sound card behind the interface's own hub.
    # Generic chips name no radio, so the operator chooses the model.
    tree.usb("1-2", "1a40", "0101")
    bridge = tree.usb("1-2.1", "1a86", "7523", product="USB Serial")
    tree.tty(tree.interface(bridge, 0), "ttyUSB0", "usb-1a86_USB_Serial-if00-port0")
    codec = tree.usb("1-2.2", "0d8c", "013c", product="USB PnP Sound Device")
    tree.card(tree.interface(codec, 0), 1, "Device")
    (radio,) = discover(load_profiles(), tree.root).radios
    assert radio.audio is not None and radio.audio.id == "usb-1-2.2"
    assert radio.models == ()


def test_a_yaesu_dual_bridge_is_one_radio_with_both_ports(tree: Tree) -> None:
    bridge = tree.usb(
        "1-3",
        "10c4",
        "ea70",
        serial="01A2B3C4",
        product="CP2105 Dual USB to UART Bridge Controller",
    )
    for number, kernel in ((0, "ttyUSB0"), (1, "ttyUSB1")):
        tree.tty(
            tree.interface(bridge, number),
            kernel,
            "usb-Silicon_Labs_CP2105_Dual_USB_to_UART_Bridge_Controller_01A2B3C4"
            f"-if{number:02d}-port0",
        )
    (radio,) = discover(load_profiles(), tree.root).radios
    assert [p.interface for p in radio.serial] == [0, 1]
    assert "yaesu-ft710" in radio.models and "icom-ic7300" not in radio.models
