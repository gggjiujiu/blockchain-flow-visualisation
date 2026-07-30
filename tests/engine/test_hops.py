from datetime import date
from fractions import Fraction
from unittest.mock import MagicMock

import pytest

from backend.engine import hops
from backend.engine.datasource import PassbookEntry
from backend.engine.hops import ScaledSource, SpentPortion

DAY = date(2009, 1, 1)
CONN = MagicMock()


def patch_entries(monkeypatch, entries):
    monkeypatch.setattr(
        hops, "fetch_passbook_until",
        lambda conn, addr, until_block, until_tx_index, token_sid=None: entries,
    )


def test_single_source_scaled(monkeypatch):
    deposit_amount = 3
    total_outflow = 3  # tx_X drains tx_G's deposit exactly
    entries = [
        PassbookEntry(0, 0, "tx_G", deposit_amount, 0, DAY),
        PassbookEntry(1, 0, "tx_X", -total_outflow, 100, DAY),
    ]
    patch_entries(monkeypatch, entries)

    contribution = Fraction(3, 2)  # half of B's total spend
    result = hops.trace_upstream(CONN, "B", "tx_X", 1, 0, contribution)

    ratio = contribution / total_outflow
    assert result == [ScaledSource("tx_G", DAY, 0, 0, 0, deposit_amount * ratio)]


def test_multi_source_scaled(monkeypatch):
    # B received e_deposit from tx_E and f_deposit from tx_F, then spent
    # their sum in tx_X. Tracing half of that spend scales each source by 1/2.
    e_deposit = 2
    f_deposit = 1
    total_outflow = e_deposit + f_deposit
    entries = [
        PassbookEntry(10, 0, "tx_E", e_deposit, 0, DAY),
        PassbookEntry(20, 0, "tx_F", f_deposit, 100, DAY),
        PassbookEntry(30, 0, "tx_X", -total_outflow, 200, DAY),
    ]
    patch_entries(monkeypatch, entries)

    contribution = Fraction(3, 2)
    result = hops.trace_upstream(CONN, "B", "tx_X", 30, 0, contribution)

    ratio = contribution / total_outflow
    assert result == [
        ScaledSource("tx_E", DAY, 10, 0, 0, e_deposit * ratio),
        ScaledSource("tx_F", DAY, 20, 0, 100, f_deposit * ratio),
    ]


def test_position_tx_sid_mismatch_raises(monkeypatch):
    entries = [PassbookEntry(30, 0, "tx_X", -3, 200, DAY)]
    patch_entries(monkeypatch, entries)

    with pytest.raises(RuntimeError, match="mismatch"):
        hops.trace_upstream(CONN, "B", "tx_WRONG", 30, 0, Fraction(3, 2))


def test_no_entries_at_position_raises(monkeypatch):
    patch_entries(monkeypatch, [])

    with pytest.raises(RuntimeError, match="no passbook entry"):
        hops.trace_upstream(CONN, "B", "tx_X", 30, 0, Fraction(3, 2))


def test_target_not_outflow_raises(monkeypatch):
    entries = [PassbookEntry(30, 0, "tx_X", 3, 200, DAY)]  # deposit, not an outflow
    patch_entries(monkeypatch, entries)

    with pytest.raises(ValueError, match="not an outflow"):
        hops.trace_upstream(CONN, "B", "tx_X", 30, 0, Fraction(1, 1))


def test_contribution_exceeding_total_outflow_raises(monkeypatch):
    entries = [PassbookEntry(30, 0, "tx_X", -3, 200, DAY)]
    patch_entries(monkeypatch, entries)

    with pytest.raises(ValueError, match="exceeds"):
        hops.trace_upstream(CONN, "B", "tx_X", 30, 0, Fraction(4, 1))


def test_trace_spend_works_on_a_passbook_already_in_hand():
    # same hop as trace_upstream, minus the fetch: the passbook ends at
    # the traced spend, and tx_index tells entries in one block apart
    entries = [
        PassbookEntry(30, 0, "tx_A", 5, 0, DAY),
        PassbookEntry(30, 1, "tx_B", 4, 0, DAY),
        PassbookEntry(30, 2, "tx_X", -5, 0, DAY),
    ]
    result = hops.trace_spend(entries, "B", "tx_X", 30, 2, Fraction(5))

    assert result == [ScaledSource("tx_A", DAY, 30, 0, 0, Fraction(5))]


def test_trace_spend_rejects_a_passbook_that_ends_elsewhere():
    # the caller must bound the fetch at the traced spend; a passbook
    # running past it is a caller bug, not something to silently trim
    entries = [
        PassbookEntry(30, 0, "tx_X", -3, 200, DAY),
        PassbookEntry(40, 0, "tx_LATE", 9, 300, DAY),
    ]
    with pytest.raises(RuntimeError, match="position mismatch"):
        hops.trace_spend(entries, "B", "tx_X", 30, 0, Fraction(3))


def entry(block, net, tx_sid, tx_index=0):
    return PassbookEntry(block, tx_index, tx_sid, net, block * 10, DAY)


def test_trace_onward_follows_the_deposit_into_a_later_spend():
    # E received our 5 and spent all of it later
    entries = [entry(20, 5, "tx_ours"), entry(30, -5, "tx_spend")]
    trail = hops.trace_onward(entries, "E", "tx_ours", 20, 0, Fraction(5))

    assert trail.spent == [SpentPortion(entries[1], Fraction(5))]
    assert trail.remaining == 0


def test_trace_onward_takes_our_share_of_a_shared_deposit():
    # E's deposit was 7, of which 5 is ours; a spend of 2 from that lot
    # takes 5/7 of it, since the lot is one pot of mixed money
    entries = [entry(10, 3, "tx_old"), entry(20, 7, "tx_ours"), entry(30, -5, "tx_spend")]
    trail = hops.trace_onward(entries, "E", "tx_ours", 20, 0, Fraction(5))

    assert trail.spent == [SpentPortion(entries[2], Fraction(10, 7))]
    assert trail.remaining == Fraction(25, 7)


def test_trace_onward_when_older_money_goes_first():
    # FIFO empties E's own older deposit before touching ours, so the
    # trail stops here even though E did spend in the window
    entries = [entry(10, 4, "tx_old"), entry(20, 5, "tx_ours"), entry(30, -4, "tx_spend")]
    trail = hops.trace_onward(entries, "E", "tx_ours", 20, 0, Fraction(5))

    assert trail.spent == []
    assert trail.remaining == Fraction(5)


def test_trace_onward_reports_every_spend_that_drew_on_it():
    entries = [
        entry(20, 10, "tx_ours"),
        entry(30, -4, "tx_spend1"),
        entry(40, -3, "tx_spend2"),
    ]
    trail = hops.trace_onward(entries, "E", "tx_ours", 20, 0, Fraction(10))

    assert trail.spent == [
        SpentPortion(entries[1], Fraction(4)),
        SpentPortion(entries[2], Fraction(3)),
    ]
    assert trail.remaining == Fraction(3)


def test_trace_onward_stops_where_the_passbook_stops():
    # the passbook was fetched up to the window end, so what E did after
    # it is out of scope and the rest counts as still held
    entries = [entry(20, 6, "tx_ours")]
    trail = hops.trace_onward(entries, "E", "tx_ours", 20, 0, Fraction(6))

    assert (trail.spent, trail.remaining) == ([], Fraction(6))


def test_trace_onward_replays_from_the_zero_point_before_the_deposit():
    # E emptied out at block 15, so nothing before that can be spent
    # first; our deposit is next in the queue and goes straight away
    entries = [
        entry(10, 8, "tx_ancient"),
        entry(15, -8, "tx_empties"),
        entry(20, 5, "tx_ours"),
        entry(30, -5, "tx_spend"),
    ]
    trail = hops.trace_onward(entries, "E", "tx_ours", 20, 0, Fraction(5))

    assert trail.spent == [SpentPortion(entries[3], Fraction(5))]


def test_trace_onward_parts_always_add_back_up():
    entries = [entry(10, 2, "tx_old"), entry(20, 9, "tx_ours"), entry(30, -7, "tx_spend")]
    contribution = Fraction(4)
    trail = hops.trace_onward(entries, "E", "tx_ours", 20, 0, contribution)

    assert sum(p.amount for p in trail.spent) + trail.remaining == contribution


def test_trace_onward_needs_an_entry_at_that_position():
    entries = [entry(20, 5, "tx_ours")]

    with pytest.raises(RuntimeError, match="no passbook entry"):
        hops.trace_onward(entries, "E", "tx_ours", 25, 0, Fraction(5))


def test_trace_onward_rejects_a_position_holding_another_tx():
    entries = [entry(20, 5, "tx_other")]

    with pytest.raises(RuntimeError, match="mismatch"):
        hops.trace_onward(entries, "E", "tx_ours", 20, 0, Fraction(5))


def test_trace_onward_rejects_an_outflow_as_the_target():
    entries = [entry(20, -5, "tx_ours")]

    with pytest.raises(ValueError, match="not a deposit"):
        hops.trace_onward(entries, "E", "tx_ours", 20, 0, Fraction(5))


def test_trace_onward_rejects_more_than_the_deposit():
    entries = [entry(20, 5, "tx_ours")]

    with pytest.raises(ValueError, match="exceeds"):
        hops.trace_onward(entries, "E", "tx_ours", 20, 0, Fraction(6))
