from datetime import date
from fractions import Fraction
from unittest.mock import MagicMock

import pytest

from backend import chains
from backend.engine.counterparties import (
    attribute_deposit,
    attribute_spend,
    read_payer,
    read_recipient,
    take,
)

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

    result = dict(take(attribute_deposit(conn, CHAIN, "A", "tx_aaa", 0, DAY), amount))

    total = b_contribution + c_contribution
    assert result == {
        "B": Fraction(amount * b_contribution, total),
        "C": Fraction(amount * c_contribution, total),
    }


def test_single_payer_gets_full_amount():
    b_contribution = 10
    amount = 4  # arbitrary; a sole payer always gets the full amount

    conn = conn_with_rows([("B", str(b_contribution), True), ("A", "10", False)])
    result = dict(take(attribute_deposit(conn, CHAIN, "A", "tx1", 0, DAY), amount))

    assert result == {"B": Fraction(amount * b_contribution, b_contribution)}


def test_amount_exceeding_seed_net_deposit_raises():
    # A's net deposit in this tx is only 3 (withdrawal 1, deposit 4);
    # asking to split 10 makes no sense — nothing in the tx can fund that.
    seed_net_deposit = 3
    amount = seed_net_deposit + 1

    conn = conn_with_rows([("B", "5", True), ("A", "1", True), ("A", "4", False)])
    with pytest.raises(ValueError, match="exceeds"):
        take(attribute_deposit(conn, CHAIN, "A", "tx1", 0, DAY), amount)


def test_mint_has_no_payers():
    amount = 5000000000
    conn = conn_with_rows([("A", str(amount), False)])
    result = take(attribute_deposit(conn, CHAIN, "A", "tx_mint", 0, DAY), amount)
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
    result = dict(take(attribute_deposit(conn, CHAIN, "A", "tx1", 0, DAY), amount))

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
    result = dict(take(attribute_deposit(conn, CHAIN, "A", "tx1", 0, DAY), amount))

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
    result = dict(take(attribute_spend(conn, CHAIN, "A", "tx1", 0, DAY), A_SPEND))

    assert result == {
        "B": Fraction(A_SPEND * 70, PAID_IN),
        "D": Fraction(A_SPEND * 30, PAID_IN),
    }


def test_the_fee_is_what_the_edges_leave_behind():
    # A's edges add up to less than it spent, and the gap is exactly its
    # share of the fee: nobody on the chain received that part
    conn = conn_with_rows(FEE_TX_ROWS)
    edges = take(attribute_spend(conn, CHAIN, "A", "tx1", 0, DAY), A_SPEND)

    fee = 2
    assert A_SPEND - sum(share for _, share in edges) == Fraction(fee * A_SPEND, PAID_IN)


def test_one_edge_is_the_same_from_either_direction():
    # B asking who funded its deposit, and A asking where its spend went,
    # must agree on the A -> B edge
    b_deposit = 70
    inbound = dict(take(attribute_deposit(conn_with_rows(FEE_TX_ROWS), CHAIN, "B", "tx1", 0, DAY), b_deposit))
    outbound = dict(take(attribute_spend(conn_with_rows(FEE_TX_ROWS), CHAIN, "A", "tx1", 0, DAY), A_SPEND))

    assert inbound["A"] == outbound["B"]


def test_part_of_a_spend_scales_the_edges():
    conn = conn_with_rows(FEE_TX_ROWS)
    half = Fraction(A_SPEND, 2)
    result = dict(take(attribute_spend(conn, CHAIN, "A", "tx1", 0, DAY), half))

    assert result == {
        "B": Fraction(half * 70, PAID_IN),
        "D": Fraction(half * 30, PAID_IN),
    }


def test_a_spend_that_reached_nobody_has_no_edges():
    # every output went back to A, so the whole net spend was the fee
    conn = conn_with_rows([("A", "10", True), ("A", "9", False)])

    assert take(attribute_spend(conn, CHAIN, "A", "tx1", 0, DAY), 1) == []


def test_amount_exceeding_seed_net_spend_raises():
    # A's net spend is 1 (withdrawal 10, change 9); splitting 5 makes no sense
    conn = conn_with_rows([("A", "10", True), ("A", "9", False), ("B", "1", False)])

    with pytest.raises(ValueError, match="exceeds"):
        take(attribute_spend(conn, CHAIN, "A", "tx1", 0, DAY), 5)


def test_a_net_payer_is_not_a_recipient():
    # C pays into the same tx; it is not somewhere A's money went
    conn = conn_with_rows([
        ("A", "10", True), ("C", "5", True), ("B", "15", False),
    ])
    result = dict(take(attribute_spend(conn, CHAIN, "A", "tx1", 0, DAY), 10))

    assert result == {"B": Fraction(10 * 15, 15)}


# On a chain that records transfers as pairs of rows, the counterparty is
# read rather than split. transfer_halves returns (sender, receiver), each
# (category, address, amount) or None.
ETH = chains.get("ethereum")
TOKEN = "ethereum-mainnet_0xtoken"


def eth_conn(rows):
    return conn_with_rows(rows)


def test_read_payer_is_the_one_sender():
    conn = eth_conn([("withdrawal", "B", "10"), ("deposit", "A", "10")])
    assert take(read_payer(conn, ETH, "A", "tx1", 3, DAY, TOKEN), 10) == [("B", Fraction(10))]


def test_read_payer_takes_only_the_portion_asked_for():
    conn = eth_conn([("withdrawal", "B", "10"), ("deposit", "A", "10")])
    assert take(read_payer(conn, ETH, "A", "tx1", 3, DAY, TOKEN), Fraction(5, 2)) == [
        ("B", Fraction(5, 2)),
    ]


def test_read_payer_of_a_mint_has_nobody_behind_it():
    conn = eth_conn([("mint", "A", "10")])
    assert take(read_payer(conn, ETH, "A", "tx1", 3, DAY, TOKEN), 10) == []


def test_read_payer_rejects_a_transfer_someone_else_received():
    conn = eth_conn([("withdrawal", "B", "10"), ("deposit", "C", "10")])
    with pytest.raises(RuntimeError, match="was received by C"):
        take(read_payer(conn, ETH, "A", "tx1", 3, DAY, TOKEN), 10)


def test_read_payer_rejects_more_than_was_received():
    conn = eth_conn([("withdrawal", "B", "10"), ("deposit", "A", "10")])
    with pytest.raises(ValueError, match="exceeds"):
        take(read_payer(conn, ETH, "A", "tx1", 3, DAY, TOKEN), 11)


def test_read_payer_needs_the_token_named():
    # native and token transfers are numbered separately, so a pair alone
    # can name two different transfers of one transaction
    with pytest.raises(ValueError, match="needs the token named"):
        take(read_payer(eth_conn([]), ETH, "A", "tx1", 3, DAY, None), 10)


def test_read_recipient_is_the_one_receiver():
    conn = eth_conn([("withdrawal", "A", "10"), ("deposit", "R", "10")])
    assert take(read_recipient(conn, ETH, "A", "tx1", 3, DAY, TOKEN), 10) == [("R", Fraction(10))]


def test_read_recipient_of_a_burn_has_nobody_in_front_of_it():
    conn = eth_conn([("burn", "A", "10")])
    assert take(read_recipient(conn, ETH, "A", "tx1", 3, DAY, TOKEN), 10) == []


def test_read_recipient_rejects_a_transfer_someone_else_spent():
    conn = eth_conn([("withdrawal", "B", "10"), ("deposit", "R", "10")])
    with pytest.raises(RuntimeError, match="was spent by B"):
        take(read_recipient(conn, ETH, "A", "tx1", 3, DAY, TOKEN), 10)


def test_a_half_with_the_wrong_category_is_not_taken_for_a_mint():
    # a deposit with no withdrawal beside it should say mint; anything else
    # means the read picked up the wrong rows
    conn = eth_conn([("deposit", "A", "10")])
    with pytest.raises(RuntimeError, match="not mint"):
        take(read_payer(conn, ETH, "A", "tx1", 3, DAY, TOKEN), 10)


def test_two_rows_on_one_side_of_a_transfer_raise():
    conn = eth_conn([("withdrawal", "B", "10"), ("withdrawal", "C", "10")])
    with pytest.raises(RuntimeError, match="two rows on the same side"):
        take(read_payer(conn, ETH, "A", "tx1", 3, DAY, TOKEN), 10)
