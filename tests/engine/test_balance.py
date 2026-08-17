import pytest

from backend.engine.balance import find_replay_start, running_balance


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
