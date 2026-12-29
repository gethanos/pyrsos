# SPDX-License-Identifier: AGPL-3.0-or-later
"""Lists of what happened lately (decision 0156)."""

import copy
import pickle

from pyrsos.recent import Recent


def test_the_last_ones_stay_and_no_more_than_twice_as_many() -> None:
    kept: Recent[int] = Recent(3)
    for n in range(100):
        kept.append(n)
        assert len(kept) <= 6 and kept[-3:] == list(range(max(0, n - 2), n + 1))
    assert copy.copy(kept) == pickle.loads(pickle.dumps(kept)) == kept
