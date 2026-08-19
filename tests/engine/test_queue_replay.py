from datetime import date

import pytest

from backend.engine.methods import drain_fifo, drain_lifo
from backend.engine.queue_replay import (
    AttributedSource,
    QueueLot,
    WindowAttribution,
    attribute_outflow,
    attribute_window,
    harvest_residuals,
    trace_lot_forward,
    verify_window,
)

DAY = date(2009, 1, 1)


def test_full_from_first_lot(make_entry):
    # queue [tx0:2, tx1:3], outflow -2 exactly drains the oldest lot
    entries = [make_entry(0, 2), make_entry(1, 3), make_entry(2, -2)]
    assert attribute_outflow(entries, 0, 2, drain_fifo) == [
        AttributedSource("tx0", DAY, 0, 0, 0, 0, 2),
    ]


def test_split_across_two_lots(make_entry):
    entries = [make_entry(0, 2), make_entry(1, 3), make_entry(2, -4)]
    assert attribute_outflow(entries, 0, 2, drain_fifo) == [
        AttributedSource("tx0", DAY, 0, 0, 0, 0, 2),
        AttributedSource("tx1", DAY, 1, 0, 0, 100, 2),
    ]


def test_lifo_spends_the_newest_lot_first(make_entry):
    # the same passbook as test_split_across_two_lots, and the two methods
    # disagree completely about where the money came from
    entries = [make_entry(0, 2), make_entry(1, 3), make_entry(2, -2)]
    assert attribute_outflow(entries, 0, 2, drain_lifo) == [
        AttributedSource("tx1", DAY, 1, 0, 0, 100, 2),
    ]


def test_lifo_splits_across_two_lots_from_the_back(make_entry):
    entries = [make_entry(0, 2), make_entry(1, 3), make_entry(2, -4)]
    assert attribute_outflow(entries, 0, 2, drain_lifo) == [
        AttributedSource("tx1", DAY, 1, 0, 0, 100, 3),
        AttributedSource("tx0", DAY, 0, 0, 0, 0, 1),
    ]


def test_lifo_leaves_the_oldest_deposit_sitting_in_the_queue(make_entry):
    # +2 +3 -3: LIFO takes the whole of the newer lot, so the older one is
    # still untouched at the end, where FIFO would have drained it
    entries = [make_entry(0, 2), make_entry(1, 3), make_entry(2, -3)]
    result = attribute_window(entries, 0, 0, drain_lifo)

    assert result.outflows == [(entries[2], [AttributedSource("tx1", DAY, 1, 0, 0, 100, 3)])]
    assert result.final_queue == [QueueLot("tx0", DAY, 0, 0, 0, 0, 2, 2)]


def test_outflow_after_zero_point_attributes_to_oldest_deposit(make_entry):
    # +1(zero) +2 +3 -1 -> replay from index 1, outflow attributed to the +2
    entries = [make_entry(0, 1), make_entry(1, 2), make_entry(2, 3), make_entry(3, -1)]
    assert attribute_outflow(entries, 1, 3, drain_fifo) == [
        AttributedSource("tx1", DAY, 1, 0, 0, 100, 1),
    ]


def test_exact_drain_removes_lot(make_entry):
    entries = [make_entry(0, 2), make_entry(1, 3), make_entry(2, -2), make_entry(3, -3)]
    assert attribute_outflow(entries, 0, 3, drain_fifo) == [
        AttributedSource("tx1", DAY, 1, 0, 0, 100, 3),
    ]


def test_target_not_outflow_raises(make_entry):
    entries = [make_entry(0, 2), make_entry(1, 3)]
    with pytest.raises(ValueError, match="not an outflow"):
        attribute_outflow(entries, 0, 1, drain_fifo)


def test_target_index_before_replay_start_raises(make_entry):
    # entry 1 is a real outflow (net<0), so it clears the "is it an outflow"
    # check and reaches the range check inside replay
    entries = [make_entry(0, 2), make_entry(1, -1), make_entry(2, 3)]
    with pytest.raises(ValueError, match="must be in"):
        attribute_outflow(entries, 2, 1, drain_fifo)


def test_replay_start_too_late_raises_mid_replay(make_entry):
    # wrong replay_start=0: entry0 is itself an outflow against an empty queue
    entries = [make_entry(0, -1), make_entry(1, 2), make_entry(2, -2)]
    with pytest.raises(RuntimeError, match="queue empty"):
        attribute_outflow(entries, 0, 2, drain_fifo)


def test_replay_start_too_late_target_underfunded(make_entry):
    # mid-replay is fine, but the queue only covers 2 of the target's 5
    entries = [make_entry(0, 2), make_entry(1, -5)]
    with pytest.raises(RuntimeError, match="queue empty"):
        attribute_outflow(entries, 0, 1, drain_fifo)


def test_window_interleaved_deposits_and_outflows(make_entry):
    # +1 -1 +1 -1, all inside the window: one pass explains both outflows,
    # and the second cannot reach the first deposit (already spent)
    entries = [make_entry(0, 1), make_entry(1, -1), make_entry(2, 1), make_entry(3, -1)]
    result = attribute_window(entries, 0, 0, drain_fifo)
    assert result.outflows == [
        (entries[1], [AttributedSource("tx0", DAY, 0, 0, 0, 0, 1)]),
        (entries[3], [AttributedSource("tx2", DAY, 2, 0, 0, 200, 1)]),
    ]
    assert result.final_queue == []


def test_window_pre_window_outflow_drains_silently(make_entry):
    # window starts at ts 200: tx1 spends tx0 without being reported,
    # so tx3 can only be funded by tx2
    entries = [make_entry(0, 2), make_entry(1, -2), make_entry(2, 3), make_entry(3, -1)]
    result = attribute_window(entries, 0, 200, drain_fifo)
    assert result.outflows == [
        (entries[3], [AttributedSource("tx2", DAY, 2, 0, 0, 200, 1)]),
    ]


def test_window_outflow_splits_across_lots(make_entry):
    entries = [make_entry(0, 2), make_entry(1, 3), make_entry(2, -4)]
    result = attribute_window(entries, 0, 0, drain_fifo)
    assert result.outflows == [
        (entries[2], [
            AttributedSource("tx0", DAY, 0, 0, 0, 0, 2),
            AttributedSource("tx1", DAY, 1, 0, 0, 100, 2),
        ]),
    ]


def test_window_two_outflows_share_one_lot(make_entry):
    entries = [make_entry(0, 5), make_entry(1, -2), make_entry(2, -2)]
    result = attribute_window(entries, 0, 0, drain_fifo)
    assert result.outflows == [
        (entries[1], [AttributedSource("tx0", DAY, 0, 0, 0, 0, 2)]),
        (entries[2], [AttributedSource("tx0", DAY, 0, 0, 0, 0, 2)]),
    ]
    # tx0 deposited 5, two outflows took 2 each, 1 left in the queue
    assert result.final_queue == [QueueLot("tx0", DAY, 0, 0, 0, 0, 5, 1)]


def test_window_no_outflows_returns_empty(make_entry):
    # no outflows to explain, but the deposits still pile up in the queue
    entries = [make_entry(0, 2), make_entry(1, 3)]
    result = attribute_window(entries, 0, 0, drain_fifo)
    assert result.outflows == []
    assert result.final_queue == [
        QueueLot("tx0", DAY, 0, 0, 0, 0, 2, 2),
        QueueLot("tx1", DAY, 1, 0, 0, 100, 3, 3),
    ]


def test_window_respects_replay_start(make_entry):
    # replay_start=1 skips tx0 (before the zero point), so the outflow
    # is funded by tx1, not tx0
    entries = [make_entry(0, 9), make_entry(1, 2), make_entry(2, -1)]
    result = attribute_window(entries, 1, 0, drain_fifo)
    assert result.outflows == [
        (entries[2], [AttributedSource("tx1", DAY, 1, 0, 0, 100, 1)]),
    ]


def test_window_final_queue_marks_partly_spent_and_untouched(make_entry):
    # tx0 partly spent (1 of 5 left), tx2 never touched (2 of 2 left):
    # deposited vs remaining tells the two cases apart
    entries = [make_entry(0, 5), make_entry(1, -4), make_entry(2, 2)]
    result = attribute_window(entries, 0, 0, drain_fifo)
    assert result.final_queue == [
        QueueLot("tx0", DAY, 0, 0, 0, 0, 5, 1),
        QueueLot("tx2", DAY, 2, 0, 0, 200, 2, 2),
    ]


def test_the_pair_index_survives_the_queue(make_entry):
    # a deposit's place inside its transaction has to reach the breakdown
    # and the leftover queue, or two transfers of one transaction cannot
    # be told apart afterwards
    entries = [make_entry(0, 5, pair=7), make_entry(1, 4, pair=2), make_entry(2, -5)]
    result = attribute_window(entries, 0, window_start_ts=0, drain=drain_fifo)

    [(_, breakdown)] = result.outflows
    assert [source.pair_index for source in breakdown] == [7]
    assert [lot.pair_index for lot in result.final_queue] == [2]


def test_two_deposits_of_one_transaction_stay_apart(make_entry):
    # one transaction paying the address twice: 4 in pair 1, 6 in pair 2.
    # An outflow of 5 empties the first and takes 1 of the second, and each
    # has to be reconciled on its own rather than as one deposit of 10
    entries = [
        make_entry(0, 4, pair=1, tx_sid="tx"),
        make_entry(0, 6, pair=2, tx_sid="tx"),
        make_entry(1, -5),
    ]
    result = attribute_window(entries, 0, 0, drain_fifo)

    [(_, breakdown)] = result.outflows
    assert [(s.pair_index, s.amount) for s in breakdown] == [(1, 4), (2, 1)]
    assert verify_window(entries, 0, result) == []


def test_trace_lot_forward_follows_one_pair_only(make_entry):
    # the same two deposits: following pair 2 must not count what the
    # outflow took from pair 1
    entries = [
        make_entry(0, 4, pair=1, tx_sid="tx"),
        make_entry(0, 6, pair=2, tx_sid="tx"),
        make_entry(1, -5),
    ]
    assert trace_lot_forward(entries, 0, "tx", 2, drain_fifo) == [(entries[2], 1)]
    assert trace_lot_forward(entries, 0, "tx", 1, drain_fifo) == [(entries[2], 4)]


def test_harvest_keeps_only_in_window_lots(make_entry):
    # window starts at ts 200: tx0's leftover is pre-window and dropped;
    # tx2 sits exactly on the window start and is kept (>=)
    entries = [make_entry(0, 5), make_entry(1, -4),
               make_entry(2, 2), make_entry(3, 1)]
    result = attribute_window(entries, 0, 200, drain_fifo)
    assert harvest_residuals(result.final_queue, 200) == [
        QueueLot("tx2", DAY, 2, 0, 0, 200, 2, 2),
        QueueLot("tx3", DAY, 3, 0, 0, 300, 1, 1),
    ]


def test_harvest_empty_queue(make_entry):
    entries = [make_entry(0, 1), make_entry(1, -1)]
    result = attribute_window(entries, 0, 0, drain_fifo)
    assert harvest_residuals(result.final_queue, 0) == []


def test_window_underfunded_outflow_raises(make_entry):
    entries = [make_entry(0, 2), make_entry(1, -5)]
    with pytest.raises(RuntimeError, match="queue empty"):
        attribute_window(entries, 0, 0, drain_fifo)


def test_verify_window_deposit_split_between_outflows_and_residual(make_entry):
    # tx0 deposits 6: two outflows take 2 and 3, the queue keeps 1
    entries = [make_entry(0, 6), make_entry(1, -2), make_entry(2, -3)]
    result = attribute_window(entries, 0, 0, drain_fifo)
    assert verify_window(entries, 0, result) == []


def test_verify_window_untouched_deposit(make_entry):
    # nothing spent it, so the whole deposit sits in the residual side
    entries = [make_entry(0, 4)]
    result = attribute_window(entries, 0, 0, drain_fifo)
    assert verify_window(entries, 0, result) == []


def test_verify_window_skips_pre_window_deposits(make_entry):
    # tx0 arrives before the window and is spent by a pre-window outflow
    # that goes unreported; checking it would look like a shortfall
    entries = [make_entry(0, 5), make_entry(1, -5), make_entry(2, 3)]
    result = attribute_window(entries, 0, 200, drain_fifo)
    assert verify_window(entries, 200, result) == []


def test_verify_window_reports_a_deposit_that_does_not_add_up(make_entry):
    # a doctored result: the residual lot lost 1 unit that no outflow took
    entries = [make_entry(0, 6), make_entry(1, -2)]
    result = attribute_window(entries, 0, 0, drain_fifo)
    short = QueueLot("tx0", DAY, 0, 0, 0, 0, 6, 3)
    tampered = WindowAttribution(result.outflows, [short])

    assert verify_window(entries, 0, tampered) == [
        "tx0 pair 0: deposited 6, spent 2, residual 3, off by 1",
    ]


def test_trace_lot_forward_reports_the_outflows_that_drew_on_a_deposit(make_entry):
    # tx0 deposits 5, tx1 takes 2 of it and tx2 the other 3
    entries = [make_entry(0, 5), make_entry(1, -2), make_entry(2, -3)]

    assert trace_lot_forward(entries, 0, "tx0", 0, drain_fifo) == [(entries[1], 2), (entries[2], 3)]


def test_trace_lot_forward_ignores_outflows_that_took_older_money(make_entry):
    # FIFO empties tx0 before reaching tx1, the deposit being watched
    entries = [make_entry(0, 4), make_entry(1, 5), make_entry(2, -4)]

    assert trace_lot_forward(entries, 0, "tx1", 0, drain_fifo) == []


def test_trace_lot_forward_stops_once_the_deposit_is_spent(make_entry):
    # the deposit is gone after tx1; tx2 would raise on an empty queue if
    # the walk carried on, so reaching the end proves it stopped
    entries = [make_entry(0, 3), make_entry(1, -3), make_entry(2, -9)]

    assert trace_lot_forward(entries, 0, "tx0", 0, drain_fifo) == [(entries[1], 3)]
