from datetime import date
from fractions import Fraction
from unittest.mock import MagicMock

import pytest

from backend import chains
from backend.engine.counterparties import attribute_deposit

CHAIN = chains.get("bitcoin")
DAY = date(2009, 1, 1)


def conn_with_rows(rows):
    """A mock connection whose .execute(...).fetchall() returns `rows`."""
    conn = MagicMock()
    conn.execute.return_value.fetchall.return_value = rows
    return conn


def test_proportional_split_two_payers():
    b_contribution = 3
    c_contribution = 1
    amount = 1  # portion of A's deposit being split; independent of A's own rows below

    conn = conn_with_rows([
        ("A", "1", True),  # A's own row; its value doesn't matter, it just needs to be excluded
        ("B", str(b_contribution), True),
        ("C", str(c_contribution), True),
        ("A", "3", False),
    ])

    result = dict(attribute_deposit(conn, CHAIN, "A", "tx_aaa", DAY, amount))

    total = b_contribution + c_contribution
    assert result == {
        "B": Fraction(amount * b_contribution, total),
        "C": Fraction(amount * c_contribution, total),
    }


def test_single_payer_gets_full_amount():
    b_contribution = 10
    amount = 4  # arbitrary; a sole payer always gets the full amount

    conn = conn_with_rows([("B", str(b_contribution), True), ("A", "10", False)])
    result = dict(attribute_deposit(conn, CHAIN, "A", "tx1", DAY, amount))

    assert result == {"B": Fraction(amount * b_contribution, b_contribution)}


def test_amount_exceeding_seed_net_deposit_raises():
    # A's net deposit in this tx is only 3 (withdrawal 1, deposit 4);
    # asking to split 10 makes no sense — nothing in the tx can fund that.
    seed_net_deposit = 3
    amount = seed_net_deposit + 1

    conn = conn_with_rows([("B", "5", True), ("A", "1", True), ("A", "4", False)])
    with pytest.raises(ValueError, match="exceeds"):
        attribute_deposit(conn, CHAIN, "A", "tx1", DAY, amount)


def test_mint_has_no_payers():
    amount = 5000000000
    conn = conn_with_rows([("A", str(amount), False)])
    result = attribute_deposit(conn, CHAIN, "A", "tx_mint", DAY, amount)
    assert result == []


def test_same_address_multiple_rows_nets_before_split():
    # B: withdrawal 3 + withdrawal 2 - deposit 2 (change back to itself) -> net 3.
    # A second payer D is required to make the assertion actually depend on
    # netting: with B as the sole payer, any positive contribution value
    # cancels out to a 100% share regardless of whether it was netted
    # correctly, so a netting bug wouldn't be caught.
    b_net_contribution = 3
    d_contribution = 1
    amount = 1

    conn = conn_with_rows([
        ("B", "3", True), ("B", "2", True), ("B", "2", False),
        ("D", str(d_contribution), True), ("A", "3", False),
    ])
    result = dict(attribute_deposit(conn, CHAIN, "A", "tx1", DAY, amount))

    total = b_net_contribution + d_contribution
    assert result == {
        "B": Fraction(amount * b_net_contribution, total),
        "D": Fraction(amount * d_contribution, total),
    }


def test_net_receiver_excluded_from_payers():
    # C only receives in this tx (net position is positive) -> not a payer,
    # even though C appears in the row list.
    b_contribution = 5
    amount = 2

    conn = conn_with_rows([
        ("B", str(b_contribution), True), ("A", "3", False), ("C", "2", False),
    ])
    result = dict(attribute_deposit(conn, CHAIN, "A", "tx1", DAY, amount))

    assert result == {"B": Fraction(amount * b_contribution, b_contribution)}
