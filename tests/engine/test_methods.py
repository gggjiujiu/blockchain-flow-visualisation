from datetime import date

import pytest

from backend.engine.methods import drain_haircut
from backend.engine.queue_replay import QueueLot

DAY = date(2009, 1, 1)


def lot(name: str, remaining: int, deposited: int | None = None) -> QueueLot:
    """A queue lot named by its transaction, at whatever block keeps the
    queue in the order it is written in."""
    index = int(name[2:])
    return QueueLot(name, DAY, index, 0, 0, index * 100,
                    deposited if deposited is not None else remaining, remaining)


def taken(queue: list[QueueLot], amount: int) -> dict[str, int]:
    """What each lot gave up, by transaction."""
    return {source.tx_sid: source.amount for source in drain_haircut(queue, amount)}


def test_each_lot_gives_up_its_share():
    queue = [lot("tx0", 100), lot("tx1", 300)]

    # A tenth of the queue, so a tenth of each lot.
    assert taken(queue, 40) == {"tx0": 10, "tx1": 30}
    assert [(l.tx_sid, l.remaining) for l in queue] == [("tx0", 90), ("tx1", 270)]


def test_the_parts_add_up_to_the_spend_when_the_shares_do_not_divide():
    queue = [lot("tx0", 90), lot("tx1", 270), lot("tx2", 200)]

    # Exact shares are 24.107, 72.321 and 53.571; the spare unit goes to
    # the largest fraction.
    assert taken(queue, 150) == {"tx0": 24, "tx1": 72, "tx2": 54}


def test_a_share_that_rounds_to_nothing_is_left_out():
    queue = [lot("tx0", 1000), lot("tx1", 5), lot("tx2", 3)]

    # The small lots are owed 0.099 and 0.059, and the one spare unit goes
    # to the largest fraction, which is the big lot's.
    assert taken(queue, 20) == {"tx0": 20}
    assert [l.remaining for l in queue] == [980, 5, 3]


def test_a_share_just_under_a_whole_unit_is_not_rounded_away():
    # One lot owed exactly 1 and a hundred owed 0.99 each. Flooring alone
    # would hand out a single unit; the leftovers are what the rest get.
    queue = [lot("tx0", 100)] + [lot(f"tx{i}", 99) for i in range(1, 101)]

    given = taken(queue, 100)

    assert sum(given.values()) == 100
    assert sorted(given.values()) == [1] * 100


def test_a_tie_is_settled_by_queue_order():
    queue = [lot("tx0", 100), lot("tx1", 100)]

    # Both are owed 2.5, and only one unit is going spare.
    assert taken(queue, 5) == {"tx0": 3, "tx1": 2}


def test_a_lot_drained_to_nothing_leaves_the_queue():
    queue = [lot("tx0", 100), lot("tx1", 300)]

    # Spending the whole balance is the one thing that empties a lot here.
    assert taken(queue, 400) == {"tx0": 100, "tx1": 300}
    assert queue == []


def test_a_partly_drained_lot_stays():
    queue = [lot("tx0", 100), lot("tx1", 300)]

    # Owed 99.75 and 299.25, so the spare unit finishes the smaller lot
    # off and the larger one is left holding the odd unit.
    drain_haircut(queue, 399)

    assert [(l.tx_sid, l.remaining) for l in queue] == [("tx1", 1)]


def test_deposited_is_left_alone_so_a_residual_can_be_told_from_an_untouched_lot():
    queue = [lot("tx0", 100), lot("tx1", 300)]

    drain_haircut(queue, 40)

    assert [(l.deposited, l.remaining) for l in queue] == [(100, 90), (300, 270)]


def test_a_queue_too_small_for_the_spend_is_an_error():
    queue = [lot("tx0", 10)]

    with pytest.raises(RuntimeError, match="queue holds 10 with 11 to deduct"):
        drain_haircut(queue, 11)


def test_an_empty_queue_is_an_error_rather_than_a_silent_nothing():
    with pytest.raises(RuntimeError):
        drain_haircut([], 1)
