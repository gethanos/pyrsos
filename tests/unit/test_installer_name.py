# SPDX-License-Identifier: AGPL-3.0-or-later
"""The name of the Windows installer (decision 0162)."""

import pytest

from tools.installer.build import file_name


def test_the_version_is_in_the_name_and_between_releases_the_commit() -> None:
    assert file_name("0.4.0", "0123456789ab", "v0.4.0") == "Pyrsos-Setup-0.4.0.exe"
    assert file_name("0.4.0", "0123456789ab", None) == "Pyrsos-Setup-0.4.0-0123456789ab.exe"
    changed = file_name("0.4.0", "0123456789ab with changes", None)
    assert changed == "Pyrsos-Setup-0.4.0-0123456789ab-with-changes.exe"
    with pytest.raises(SystemExit, match="does not name version 0.4.0"):
        file_name("0.4.0", "0123456789ab", "v0.5.0")
