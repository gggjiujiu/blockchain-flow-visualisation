from datetime import date

import pytest

from backend.engine.datasource import PassbookEntry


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
