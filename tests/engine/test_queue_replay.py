from datetime import date

import pytest

from backend.engine.queue_replay import AttributedSource, attribute_outflow

DAY = date(2009, 1, 1)


def test_full_from_first_lot(make_entry):
    # queue [tx0:2, tx1:3], outflow -2 exactly drains the oldest lot
    entries = [make_entry(0, 2), make_entry(1, 3), make_entry(2, -2)]
    assert attribute_outflow(entries, 0, 2) == [
        AttributedSource("tx0", DAY, 0, 0, 2),
    ]


def test_split_across_two_lots(make_entry):
    entries = [make_entry(0, 2), make_entry(1, 3), make_entry(2, -4)]
    assert attribute_outflow(entries, 0, 2) == [
        AttributedSource("tx0", DAY, 0, 0, 2),
        AttributedSource("tx1", DAY, 1, 0, 2),
    ]


def test_outflow_after_zero_point_attributes_to_oldest_deposit(make_entry):
    # +1(zero) +2 +3 -1 -> replay from index 1, outflow attributed to the +2
    entries = [make_entry(0, 1), make_entry(1, 2), make_entry(2, 3), make_entry(3, -1)]
    assert attribute_outflow(entries, 1, 3) == [
        AttributedSource("tx1", DAY, 1, 0, 1),
    ]


def test_exact_drain_removes_lot(make_entry):
    entries = [make_entry(0, 2), make_entry(1, 3), make_entry(2, -2), make_entry(3, -3)]
    assert attribute_outflow(entries, 0, 3) == [
        AttributedSource("tx1", DAY, 1, 0, 3),
    ]


def test_target_not_outflow_raises(make_entry):
    entries = [make_entry(0, 2), make_entry(1, 3)]
    with pytest.raises(ValueError, match="not an outflow"):
        attribute_outflow(entries, 0, 1)


def test_target_index_before_replay_start_raises(make_entry):
    # entry 1 is a real outflow (net<0), so it clears the "is it an outflow"
    # check and reaches the range check inside replay_fifo
    entries = [make_entry(0, 2), make_entry(1, -1), make_entry(2, 3)]
    with pytest.raises(ValueError, match="must be in"):
        attribute_outflow(entries, 2, 1)


def test_replay_start_too_late_raises_mid_replay(make_entry):
    # wrong replay_start=0: entry0 is itself an outflow against an empty queue
    entries = [make_entry(0, -1), make_entry(1, 2), make_entry(2, -2)]
    with pytest.raises(RuntimeError, match="queue empty"):
        attribute_outflow(entries, 0, 2)


def test_replay_start_too_late_target_underfunded(make_entry):
    # mid-replay is fine, but the queue only covers 2 of the target's 5
    entries = [make_entry(0, 2), make_entry(1, -5)]
    with pytest.raises(RuntimeError, match="queue only covers"):
        attribute_outflow(entries, 0, 1)
