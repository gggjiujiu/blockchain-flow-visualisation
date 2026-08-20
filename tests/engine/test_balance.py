import pytest

from backend.engine.balance import (
    cover_shortfalls,
    cumulative,
    find_replay_start,
    running_balance,
)
from backend.engine.edges import is_unrecorded


def test_running_balance_with_zero_crossing(make_entry):
    # +1, -1 hits zero, then +2, +3, -1 keeps accumulating from there
    entries = [make_entry(0, 1), make_entry(1, -1), make_entry(2, 2),
               make_entry(3, 3), make_entry(4, -1)]
    assert running_balance("addr", entries) == [1, 0, 2, 5, 4]


def test_running_balance_never_zero(make_entry):
    entries = [make_entry(0, 5), make_entry(1, -2)]
    assert running_balance("addr", entries) == [5, 3]


def test_running_balance_negative_raises(make_entry):
    entries = [make_entry(0, 1), make_entry(1, -2)]
    with pytest.raises(RuntimeError, match="negative balance"):
        running_balance("addr", entries)


def test_replay_start_at_last_zero_point(make_entry):
    entries = [make_entry(0, 1), make_entry(1, -1), make_entry(2, 2),
               make_entry(3, 3), make_entry(4, -1)]
    assert find_replay_start("addr", entries) == 2


def test_replay_start_never_zero_is_zero(make_entry):
    entries = [make_entry(0, 5), make_entry(1, -2)]
    assert find_replay_start("addr", entries) == 0


def test_replay_start_negative_raises(make_entry):
    entries = [make_entry(0, 1), make_entry(1, -2)]
    with pytest.raises(RuntimeError, match="negative balance"):
        find_replay_start("addr", entries)


def test_replay_start_checks_past_the_boundary(make_entry):
    # the zero search stops at the window, the balance check does not
    entries = [make_entry(0, 1), make_entry(1, -1), make_entry(2, 2),
               make_entry(3, -3)]
    with pytest.raises(RuntimeError, match="negative balance"):
        find_replay_start("addr", entries, window_start_ts=250)


def test_replay_start_window_before_zero_point(make_entry):
    # zero point is at ts=100 (index 1); a window starting at ts=50
    # hasn't reached it yet, so replay starts from 0
    entries = [make_entry(0, 1), make_entry(1, -1), make_entry(2, 2),
               make_entry(3, 3), make_entry(4, -1)]
    assert find_replay_start("addr", entries, window_start_ts=50) == 0


def test_replay_start_window_after_zero_point(make_entry):
    entries = [make_entry(0, 1), make_entry(1, -1), make_entry(2, 2),
               make_entry(3, 3), make_entry(4, -1)]
    assert find_replay_start("addr", entries, window_start_ts=250) == 2


def test_replay_start_window_boundary_is_exclusive(make_entry):
    # an entry exactly at window_start_ts must NOT count toward the zero search
    entries = [make_entry(0, 1), make_entry(1, -1)]  # zero at ts=100
    assert find_replay_start("addr", entries, window_start_ts=100) == 0


def test_replay_start_end_index_is_exclusive(make_entry):
    # the zero at index 3 sits at the end boundary, so it must not count;
    # the earlier zero at index 1 is the one that wins
    entries = [make_entry(0, 1), make_entry(1, -1), make_entry(2, 2),
               make_entry(3, -2), make_entry(4, 5)]
    assert find_replay_start("addr", entries, end=3) == 2


def test_replay_start_end_index_past_a_zero(make_entry):
    entries = [make_entry(0, 1), make_entry(1, -1), make_entry(2, 2),
               make_entry(3, -2), make_entry(4, 5)]
    assert find_replay_start("addr", entries, end=4) == 4


def test_cumulative_allows_negative(make_entry):
    entries = [make_entry(0, 3), make_entry(1, -5), make_entry(2, 1)]
    assert cumulative(entries) == [3, -2, -1]


def test_cover_leaves_a_clean_passbook_alone(make_entry):
    entries = [make_entry(0, 10), make_entry(1, -4), make_entry(2, -6)]
    assert cover_shortfalls(entries) is entries


def test_cover_inserts_before_the_outflow(make_entry):
    entries = [make_entry(0, 10), make_entry(1, -16)]
    covered = cover_shortfalls(entries)
    synthetic, outflow = covered[1], entries[1]

    assert [entry.net for entry in covered] == [10, 6, -16]
    assert is_unrecorded(synthetic.tx_sid)
    # the moment the money was needed, borrowed from the outflow
    assert (synthetic.block_number, synthetic.tx_index, synthetic.pair_index) == (
        outflow.block_number, outflow.tx_index, outflow.pair_index)
    assert synthetic.block_timestamp == outflow.block_timestamp
    assert synthetic.partition_date == outflow.partition_date


def test_cover_a_passbook_that_starts_with_an_outflow(make_entry):
    entries = [make_entry(0, -5), make_entry(1, 3)]
    assert [entry.net for entry in cover_shortfalls(entries)] == [5, -5, 3]


def test_cover_tops_up_at_every_new_low(make_entry):
    # the deposit in between lifts the balance but sets no new low, so
    # only the two outflows that reach past everything held are covered
    entries = [make_entry(0, 10), make_entry(1, -16), make_entry(2, 5),
               make_entry(3, -7)]
    covered = cover_shortfalls(entries)

    assert [entry.net for entry in covered] == [10, 6, -16, 5, 2, -7]
    added = sum(entry.net for entry in covered if is_unrecorded(entry.tx_sid))
    assert added == -min(cumulative(entries))


def test_cover_keeps_transfers_of_one_transaction_apart(make_entry):
    # two transfers of one transaction, only the second one short: the
    # synthetic row must land on that one, not on the pair before it
    entries = [make_entry(0, 10, tx_sid="tx0"),
               make_entry(9, -4, pair=166, tx_sid="tx9"),
               make_entry(9, -9, pair=167, tx_sid="tx9")]
    covered = cover_shortfalls(entries)

    assert [entry.net for entry in covered] == [10, -4, 3, -9]
    assert covered[2].pair_index == 167
    assert covered[2].tx_sid != covered[3].tx_sid


def test_cover_holds_its_invariants(make_entry):
    entries = [make_entry(0, -5), make_entry(1, 3), make_entry(2, -4),
               make_entry(3, 20), make_entry(4, -1), make_entry(5, -30, pair=2)]
    covered = cover_shortfalls(entries)

    assert all(balance >= 0 for balance in cumulative(covered))
    # real rows keep their content and their order, only spaced out
    assert [e for e in covered if not is_unrecorded(e.tx_sid)] == entries
    keys = [(e.block_number, e.tx_index, e.pair_index) for e in covered]
    assert keys == sorted(keys)
    for i, entry in enumerate(covered):
        if is_unrecorded(entry.tx_sid):
            after = covered[i + 1]
            assert after.net < 0
            assert (after.block_number, after.tx_index, after.pair_index) == (
                entry.block_number, entry.tx_index, entry.pair_index)


def test_cover_makes_the_replay_usable(make_entry):
    entries = [make_entry(0, 10), make_entry(1, -16), make_entry(2, 5)]
    with pytest.raises(RuntimeError, match="negative balance"):
        find_replay_start("addr", entries)

    covered = cover_shortfalls(entries)
    assert running_balance("addr", covered) == [10, 16, 0, 5]
    assert find_replay_start("addr", covered) == 3
