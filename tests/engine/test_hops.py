from datetime import date
from fractions import Fraction
from unittest.mock import MagicMock

import pytest

from backend.engine import hops
from backend.engine.datasource import PassbookEntry
from backend.engine.hops import ScaledSource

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
