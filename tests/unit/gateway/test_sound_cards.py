# SPDX-License-Identifier: AGPL-3.0-or-later
"""The station's sound card is found by its identity, or not at all (T7.8; decision
0119)."""

import sys
from pathlib import Path

import pytest

from pyrsos.gateway.devices import DeviceRef
from pyrsos.gateway.sound.cards import (
    CardError,
    CardMoved,
    card_title,
    held_by,
    held_message,
    pcm_name,
)

pytestmark = pytest.mark.skipif(
    sys.platform != "linux", reason="cards are found in Linux sysfs, whose names hold colons"
)

HERE = DeviceRef("usb-1-2.2", "Device")


class Usb:
    """The part of sysfs that names USB sound cards."""

    def __init__(self, root: Path) -> None:
        self.root = root
        (root / "sys/class/sound").mkdir(parents=True)

    def plug(
        self, number: int, place: str, name: str = "Device", pcm: tuple[str, ...] = ("0p", "0c")
    ) -> None:
        usb = self.root / "sys/devices/usb1" / place
        interface = usb / f"{place}:1.{number}"
        interface.mkdir(parents=True)
        (usb / "idVendor").write_text("0d8c\n")
        (usb / "idProduct").write_text("0014\n")
        sound = self.root / "sys/class/sound"
        (sound / f"card{number}").mkdir()
        (sound / f"card{number}/device").symlink_to(interface)
        (sound / f"card{number}/id").write_text(name + "\n")
        for device in pcm:
            (sound / f"pcmC{number}D{device}").mkdir()


@pytest.fixture
def usb(tmp_path: Path) -> Usb:
    return Usb(tmp_path)


@pytest.mark.parametrize("number", [0, 3])
def test_the_card_is_found_by_its_place_whatever_its_number(usb: Usb, number: int) -> None:
    usb.plug(number, "1-2.2")
    usb.plug(7, "1-3", "Headset")
    assert pcm_name(HERE, "playback", usb.root) == f"hw:{number},0"
    assert pcm_name(HERE, "capture", usb.root) == f"hw:{number},0"


def test_the_operator_reads_the_name_of_the_cards_usb_device(usb: Usb) -> None:
    ref = DeviceRef("usb-1-2.2", "Device")
    assert card_title(ref, usb.root) == "Device"  # it is not there
    usb.plug(3, "1-2.2")
    assert card_title(ref, usb.root) == "Device"  # it has no other name
    (usb.root / "sys/devices/usb1/1-2.2/product").write_text("USB Audio Device\n")
    assert card_title(ref, usb.root) == "USB Audio Device"
    assert card_title(DeviceRef("alsa:null", None), usb.root) == "alsa:null"


def test_no_other_card_takes_the_place_of_a_missing_one(usb: Usb) -> None:
    with pytest.raises(CardError, match="Device at usb-1-2.2 is missing .*present: none"):
        pcm_name(HERE, "playback", usb.root)
    usb.plug(1, "1-3")  # the only one, and of the same name
    with pytest.raises(CardError, match="is missing .*present: Device at usb-1-3"):
        pcm_name(HERE, "playback", usb.root)


def test_the_only_card_of_the_same_name_elsewhere_is_said(usb: Usb) -> None:
    # Decision 0141: the operator is asked about this one, and about no other.
    usb.plug(1, "1-3", "Device_1")
    usb.plug(2, "1-4", "Headset")
    with pytest.raises(CardMoved, match="Device at usb-1-2.2 is missing") as moved:
        pcm_name(HERE, "playback", usb.root)
    assert moved.value.card.id == "usb-1-3"
    with pytest.raises(CardError) as unnamed:  # a station file that has no name for it
        pcm_name(DeviceRef(HERE.id), "playback", usb.root)
    assert not isinstance(unnamed.value, CardMoved)
    usb.plug(3, "1-5")  # two of them: which one cannot be known
    with pytest.raises(CardError) as twins:
        pcm_name(HERE, "playback", usb.root)
    assert not isinstance(twins.value, CardMoved)


def test_another_card_at_the_same_place_is_refused(usb: Usb) -> None:
    usb.plug(1, "1-2.2", "Headset")
    with pytest.raises(CardError, match="at usb-1-2.2 is Headset, not Device"):
        pcm_name(HERE, "playback", usb.root)


def test_the_mark_of_a_second_card_of_the_same_name_does_not_matter(usb: Usb) -> None:
    # ALSA calls the second one Device_1, whichever comes second at this start.
    usb.plug(0, "1-3", "Device")
    usb.plug(1, "1-2.2", "Device_1")
    assert pcm_name(HERE, "playback", usb.root) == "hw:1,0"


def test_two_cards_that_cannot_be_told_apart_are_refused(usb: Usb) -> None:
    usb.plug(1, "1-2.2")
    twin = usb.root / "sys/class/sound/card2"
    twin.mkdir()
    (twin / "device").symlink_to((usb.root / "sys/class/sound/card1/device").readlink())
    (twin / "id").write_text("Device_1\n")
    with pytest.raises(CardError, match="more than one sound card is at usb-1-2.2"):
        pcm_name(HERE, "playback", usb.root)


def test_a_card_without_the_direction_says_so(usb: Usb) -> None:
    usb.plug(1, "1-2.2", pcm=("0p",))
    assert pcm_name(HERE, "playback", usb.root) == "hw:1,0"
    with pytest.raises(CardError, match="has no capture"):
        pcm_name(HERE, "capture", usb.root)


def test_an_alsa_device_named_by_the_operator_is_taken_as_it_is(tmp_path: Path) -> None:
    assert pcm_name(DeviceRef("alsa:plughw:Loopback,0"), "capture", tmp_path) == "plughw:Loopback,0"


def test_a_card_in_use_is_named_with_its_holder_and_what_to_do(tmp_path: Path) -> None:
    assert held_by("hw:1,0", "playback", tmp_path) == ""
    process = tmp_path / "proc/321"
    (process / "fd").mkdir(parents=True)
    (process / "comm").write_text("pipewire\n")
    (process / "fd/9").symlink_to("/dev/snd/pcmC1D0p")
    assert held_by("hw:1,0", "playback", tmp_path) == "pipewire (321)"
    assert held_by("hw:1,0", "capture", tmp_path) == ""
    message = held_message(HERE, "hw:1,0", "playback", tmp_path)
    assert "Device is in use by pipewire (321)" in message and "to Off" in message
