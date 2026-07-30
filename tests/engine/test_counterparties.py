from datetime import date
from fractions import Fraction
from unittest.mock import MagicMock

import pytest

from backend import chains
from backend.engine.counterparties import attribute_deposit, attribute_spend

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


# A spends 60 and takes 8 back as change (net 52); C spends 50; B receives
# 70 and D receives 30. The 2 that nobody receives is the fee.
FEE_TX_ROWS = [
    ("A", "60", True), ("A", "8", False),
    ("C", "50", True),
    ("B", "70", False), ("D", "30", False),
]
A_SPEND, PAID_IN = 52, 102


def test_spend_split_between_recipients():
    conn = conn_with_rows(FEE_TX_ROWS)
    result = dict(attribute_spend(conn, CHAIN, "A", "tx1", DAY, A_SPEND))

    assert result == {
        "B": Fraction(A_SPEND * 70, PAID_IN),
        "D": Fraction(A_SPEND * 30, PAID_IN),
    }


def test_the_fee_is_what_the_edges_leave_behind():
    # A's edges add up to less than it spent, and the gap is exactly its
    # share of the fee: nobody on the chain received that part
    conn = conn_with_rows(FEE_TX_ROWS)
    edges = attribute_spend(conn, CHAIN, "A", "tx1", DAY, A_SPEND)

    fee = 2
    assert A_SPEND - sum(share for _, share in edges) == Fraction(fee * A_SPEND, PAID_IN)


def test_one_edge_is_the_same_from_either_direction():
    # B asking who funded its deposit, and A asking where its spend went,
    # must agree on the A -> B edge
    b_deposit = 70
    inbound = dict(attribute_deposit(conn_with_rows(FEE_TX_ROWS), CHAIN, "B", "tx1", DAY, b_deposit))
    outbound = dict(attribute_spend(conn_with_rows(FEE_TX_ROWS), CHAIN, "A", "tx1", DAY, A_SPEND))

    assert inbound["A"] == outbound["B"]


def test_part_of_a_spend_scales_the_edges():
    conn = conn_with_rows(FEE_TX_ROWS)
    half = Fraction(A_SPEND, 2)
    result = dict(attribute_spend(conn, CHAIN, "A", "tx1", DAY, half))

    assert result == {
        "B": Fraction(half * 70, PAID_IN),
        "D": Fraction(half * 30, PAID_IN),
    }


def test_a_spend_that_reached_nobody_has_no_edges():
    # every output went back to A, so the whole net spend was the fee
    conn = conn_with_rows([("A", "10", True), ("A", "9", False)])

    assert attribute_spend(conn, CHAIN, "A", "tx1", DAY, 1) == []


def test_amount_exceeding_seed_net_spend_raises():
    # A's net spend is 1 (withdrawal 10, change 9); splitting 5 makes no sense
    conn = conn_with_rows([("A", "10", True), ("A", "9", False), ("B", "1", False)])

    with pytest.raises(ValueError, match="exceeds"):
        attribute_spend(conn, CHAIN, "A", "tx1", DAY, 5)


def test_a_net_payer_is_not_a_recipient():
    # C pays into the same tx; it is not somewhere A's money went
    conn = conn_with_rows([
        ("A", "10", True), ("C", "5", True), ("B", "15", False),
    ])
    result = dict(attribute_spend(conn, CHAIN, "A", "tx1", DAY, 10))

    assert result == {"B": Fraction(10 * 15, 15)}
