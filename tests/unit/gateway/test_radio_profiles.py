# SPDX-License-Identifier: AGPL-3.0-or-later
"""Radio profiles shipped with the gateway (Guide 4.1; decision 0084)."""

from importlib import resources
from pathlib import Path

import pytest

from pyrsos.gateway.radio.profiles import (
    ProfileError,
    RadioProfile,
    UsbMatch,
    load_profiles,
    parse_profile,
    read_profiles,
    suggest,
)

GOOD = {
    "name": "Example R-1",
    "hamlib_model": 1,
    "ptt": "cat",
    "turnaround_ms": 300,
    "duty_fraction": 0.5,
    "verified_by": [],
}


# Hamlib include/hamlib/riglist.h: RIG_MAKE_MODEL(backend, n) is 1000 x backend + n,
# with Yaesu 1, Kenwood (and Elecraft) 2, Icom (and Xiegu) 3.
HAMLIB = {
    "elecraft-k3": 2029,
    "elecraft-k3s": 2043,
    "elecraft-kx2": 2044,
    "elecraft-kx3": 2045,
    "icom-ic705": 3085,
    "icom-ic7100": 3070,
    "icom-ic7300": 3073,
    "icom-ic7300mk2": 3094,
    "icom-ic7610": 3078,
    "kenwood-ts480": 2028,
    "kenwood-ts590s": 2031,
    "kenwood-ts590sg": 2037,
    "kenwood-ts890s": 2041,
    "xiegu-g90": 3088,
    "xiegu-x6100": 3087,
    "yaesu-ft710": 1049,
    "yaesu-ft817": 1020,
    "yaesu-ft818": 1041,
    "yaesu-ft891": 1036,
    "yaesu-ft991a": 1035,
    "yaesu-ftdx10": 1042,
    "yaesu-ftdx101d": 1040,
    "yaesu-ftdx101mp": 1044,
}


def test_the_shipped_profiles_load_and_name_their_hamlib_models() -> None:
    profiles = load_profiles()
    assert {key: p.hamlib_model for key, p in profiles.items()} == HAMLIB
    assert all(p.id == key for key, p in profiles.items())


def test_a_profile_with_a_cat_rate_tells_the_operator_to_set_it() -> None:
    # Hamlib opens the port at the profile's rate; the radio must be set to match.
    for profile in load_profiles().values():
        if profile.serial_speed is not None:
            assert any(f"{profile.serial_speed} bps" in line for line in profile.checklist), (
                profile.id
            )


def test_every_shipped_profile_asks_for_the_time_out_timer() -> None:
    # Guide 4, PTT release path 4: the setup checklist asks the operator to enable it.
    for profile in load_profiles().values():
        assert any("time-out timer" in line for line in profile.checklist), profile.id


def test_no_shipped_profile_claims_hardware_it_was_not_checked_on() -> None:
    # Unverified values are defaults; a profile is verified only by name.
    for profile in load_profiles().values():
        assert profile.verified == bool(profile.verified_by)


RADIOS = Path(__file__).resolve().parents[3] / "docs" / "radios"


def test_a_verified_profile_has_its_record_and_every_record_its_profile() -> None:
    # verified_by names who ran the radio-side procedure, and the results are in
    # docs/radios under the profile ID: a callsign without its record would claim
    # what nobody can read, a record without its profile verifies nothing.
    profiles = load_profiles()
    for profile in profiles.values():
        record = RADIOS / f"{profile.id}.md"
        if profile.verified:
            assert record.is_file(), f"{profile.id} is verified but has no {record.name}"
            text = record.read_text(encoding="utf-8")
            for callsign in profile.verified_by:
                assert f"## {callsign}," in text, f"{record.name} has no section for {callsign}"
        else:
            assert not record.exists(), f"{record.name} exists but {profile.id} is not verified"
    index = (RADIOS / "README.md").read_text(encoding="utf-8")
    for record in RADIOS.glob("*.md"):
        if record.name != "README.md":
            assert record.stem in profiles, f"{record.name} names no profile"
            assert f"({record.name})" in index, f"README.md does not list {record.name}"


def test_profile_files_carry_the_spdx_header() -> None:
    folder = resources.files("pyrsos.gateway.radio").joinpath("profiles")
    files = [f for f in folder.iterdir() if f.name.endswith(".toml")]
    assert files
    for file in files:
        first = file.read_text(encoding="utf-8").splitlines()[0]
        assert first == "# SPDX-License-Identifier: AGPL-3.0-or-later", file.name


def test_a_good_profile() -> None:
    p = parse_profile(
        "example-r1",
        GOOD
        | {
            "checklist": ["MENU > DATA: USB"],
            "usb": {"vendor": "10c4", "product": "ea60", "serial_prefix": "R-1"},
            "audio": {"name": "USB Audio CODEC"},
        },
    )
    assert p == RadioProfile(
        "example-r1",
        "Example R-1",
        1,
        "cat",
        300,
        0.5,
        (),
        ("MENU > DATA: USB",),
        UsbMatch("10c4", "ea60", "R-1"),
        "USB Audio CODEC",
    )
    assert not p.verified


def test_every_problem_is_reported_at_once() -> None:
    with pytest.raises(ProfileError) as e:
        parse_profile(
            "Bad_Name",
            {
                "name": "",
                "hamlib_model": True,
                "ptt": "foot",
                "serial_speed": 4801,
                "turnaround_ms": 9000,
                "duty_fraction": 0,
                "tune_w": 0,
                "verified_by": "SV1TEU",
                "checklist": [""],
                "extra": 1,
                "usb": {"vendor": "10C4", "product": "ea6", "serial_prefix": " x", "bus": 1},
                "audio": {"name": "", "rate": 48000},
            },
        )
    text = "\n".join(e.value.problems)
    for expected in (
        "file name must be lowercase",
        "unknown key extra",
        "name must be non-empty",
        "hamlib_model must be",
        "ptt must be one of",
        "serial_speed must be one of",
        "turnaround_ms must be",
        "duty_fraction must be",
        "tune_w must be",
        "verified_by must be",
        "checklist must be",
        "unknown key usb.bus",
        "usb.vendor must be",
        "usb.product must be",
        "usb.serial_prefix must be",
        "unknown key audio.rate",
        "audio.name must be",
    ):
        assert expected in text, expected


def test_missing_keys_are_named() -> None:
    with pytest.raises(ProfileError) as e:
        parse_profile("example-r1", {"name": "Example R-1"})
    assert {p.split(": ", 1)[1] for p in e.value.problems} == {
        "duty_fraction is missing",
        "hamlib_model is missing",
        "ptt is missing",
        "turnaround_ms is missing",
        "verified_by is missing",
    }


def test_reading_a_folder_reports_every_file(tmp_path: Path) -> None:
    (tmp_path / "example-r1.toml").write_text(
        'name = "Example R-1"\nhamlib_model = 1\nptt = "cat"\n'
        "turnaround_ms = 300\nduty_fraction = 0.5\nverified_by = []\n",
        encoding="utf-8",
    )
    (tmp_path / "example-r2.toml").write_text(
        'name = "Example R-1"\nhamlib_model = 2\nptt = "cat"\n'
        "turnaround_ms = 300\nduty_fraction = 0.5\nverified_by = []\n",
        encoding="utf-8",
    )
    (tmp_path / "broken.toml").write_text("name = ", encoding="utf-8")
    (tmp_path / "README.md").write_text("not a profile", encoding="utf-8")
    with pytest.raises(ProfileError) as e:
        read_profiles(tmp_path.iterdir())
    assert len(e.value.problems) == 2
    assert e.value.problems[0].startswith("broken: cannot be read in full")
    assert "name 'Example R-1' is also example-r1" in e.value.problems[1]
    (tmp_path / "broken.toml").unlink()
    (tmp_path / "example-r2.toml").unlink()
    assert list(read_profiles(tmp_path.iterdir())) == ["example-r1"]


def test_suggestions_put_a_serial_number_match_first() -> None:
    generic = parse_profile("generic-cp2102", GOOD | {"usb": {"vendor": "10c4", "product": "ea60"}})
    usb = {"vendor": "10c4", "product": "ea60", "serial_prefix": "R-1"}
    specific = parse_profile("example-r1", GOOD | {"name": "R-1", "usb": usb})
    other = parse_profile("example-r2", GOOD | {"name": "R-2"})
    profiles = [generic, specific, other]
    assert suggest(profiles, "10c4", "ea60", "R-1 0203") == ("example-r1", "generic-cp2102")
    assert suggest(profiles, "10c4", "ea60", "0567") == ("generic-cp2102",)
    assert suggest(profiles, "10c4", "ea60", None) == ("generic-cp2102",)
    assert suggest(profiles, "0c26", "0036", None) == ()


def test_only_a_match_that_names_the_radio_counts_as_its_own_usb() -> None:
    profiles = load_profiles()
    named = {key for key, p in profiles.items() if p.usb is not None and p.usb.names_radio}
    # The IC-7300 by its serial number string, the IC-705 by Icom's own vendor ID;
    # the Yaesu radios match only Silicon Labs' CP2105, which interfaces use too.
    assert named == {"icom-ic7300", "icom-ic705"}
    assert not UsbMatch("10c4", "ea70").names_radio
    assert UsbMatch("10c4", "ea60", "R-1").names_radio


def test_the_shipped_profiles_recognize_their_radios() -> None:
    profiles = load_profiles().values()
    assert suggest(profiles, "10c4", "ea60", "IC-7300 02038316") == ("icom-ic7300",)
    assert suggest(profiles, "10c4", "ea60", "05670043DF4A") == ()
    assert suggest(profiles, "0c26", "0036", "12001234") == ("icom-ic705",)
    # Yaesu's CP2105 dual bridge names no model: every radio built on it is offered.
    assert suggest(profiles, "10c4", "ea70", "01A2B3C4") == (
        "yaesu-ft710",
        "yaesu-ft991a",
        "yaesu-ftdx10",
        "yaesu-ftdx101d",
        "yaesu-ftdx101mp",
    )
