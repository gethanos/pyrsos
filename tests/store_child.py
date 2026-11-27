# SPDX-License-Identifier: AGPL-3.0-or-later
"""A separate process for the store tests: crashes mid-commit, races another
process to store the same message, or records Session ID halves and exits.

    python -m tests.store_child crash PATH STEP [PEER]
    python -m tests.store_child race PATH GO_FILE
    python -m tests.store_child halves PATH PEER SKIP
"""

import os
import sys
import time
from pathlib import Path

from pyrsos.apps.im import Message
from pyrsos.gateway.store import Store
from pyrsos.transport.halves import UsedHalf

MESSAGE = Message(0xFEDCBA9876543210, 1_794_916_800, "ΓΕΙΑ 73")
PEER = "DL1ABC"


def crash(path: str, step: str, peer: str = PEER) -> None:
    def fault(at: str) -> None:
        if at == step:
            os._exit(9)  # no cleanup, no rollback: the process is gone

    Store(path, fault=fault).commit_if_new(peer, MESSAGE, 1_794_916_900)
    os._exit(0)


def race(path: str, go: str) -> None:
    store = Store(path)
    while not Path(go).exists():  # both processes start the write together
        time.sleep(0.001)
    print("new" if store.commit_if_new(PEER, MESSAGE, None) else "duplicate", flush=True)


def halves(path: str, peer: str, skip: str) -> None:
    store = Store(path)
    store.db.execute("BEGIN")
    for half in range(1, 0x10000):
        if half != int(skip):
            store.save_half(UsedHalf(peer, True, half, None))
    store.db.execute("COMMIT")


if __name__ == "__main__":
    {"crash": crash, "race": race, "halves": halves}[sys.argv[1]](*sys.argv[2:])
