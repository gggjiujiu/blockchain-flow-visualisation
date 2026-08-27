from datetime import date

import pytest

from backend.engine.datasource import PassbookEntry
from backend.labels.services import Labels


class _NoLabels(Labels):
    """Nothing is known about any address, so no label stops a trace.

    What every test that is not about labels passes, so that none of them
    depend on whatever this machine's label cache happens to hold. It
    answers without any of the state the real one loads, so it does not
    build any."""

    def __init__(self):
        pass

    def get(self, address_sid):
        return None

    def prefetch(self, address_sids):
        return None


NO_LABELS = _NoLabels()


@pytest.fixture
def make_entry():
    """entry(index, net) -> PassbookEntry with block_number=index,
    tx_sid=f'tx{index}', block_timestamp=index*100.

    pair is the transfer's place inside its transaction, 0 unless a test
    is about several transfers sharing one."""
    def _make(i: int, net: int, pair: int = 0, tx_sid: str | None = None) -> PassbookEntry:
        return PassbookEntry(
            block_number=i,
            tx_index=0,
            pair_index=pair,
            tx_sid=tx_sid or f"tx{i}",
            net=net,
            block_timestamp=i * 100,
            partition_date=date(2009, 1, 1),
        )
    return _make
