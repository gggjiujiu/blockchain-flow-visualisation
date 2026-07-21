from datetime import date

import pytest

from backend.engine.datasource import PassbookEntry


@pytest.fixture
def make_entry():
    """entry(index, net) -> PassbookEntry with block_number=index,
    tx_sid=f'tx{index}', block_timestamp=index*100."""
    def _make(i: int, net: int) -> PassbookEntry:
        return PassbookEntry(
            block_number=i,
            tx_index=0,
            tx_sid=f"tx{i}",
            net=net,
            block_timestamp=i * 100,
            partition_date=date(2009, 1, 1),
        )
    return _make
