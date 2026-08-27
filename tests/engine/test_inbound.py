from datetime import date
from fractions import Fraction
from unittest.mock import MagicMock

import pytest

from backend.engine import inbound
from backend.engine.counterparties import Split
from backend.engine.datasource import PassbookEntry
from backend.engine.edges import (
    MINT,
    STOP_BELOW_THRESHOLD,
    STOP_HIGH_TRAFFIC,
    STOP_HOP_LIMIT,
    UNRECORDED,
    Edge,
    Limits,
    unrecorded_tx_sid,
    verify_conservation,
)
from backend.engine.methods import drain_fifo
from backend.engine.inbound import (
    STOP_MINT,
    STOP_SPENT_RESIDUAL,
    STOP_UNRECORDED,
    Deposit,
    expand,
    seed_deposits,
)
from backend.engine.queue_replay import AttributedSource, QueueLot, WindowAttribution

from tests.engine.conftest import NO_LABELS

DAY = date(2009, 1, 1)
CONN = MagicMock()
CHAIN = MagicMock()
# What a stubbed payer paid out in the transfer being traced, big enough
# that every amount these tests follow is a portion of it.
WHOLE_SPEND = 10 ** 6


def deposit(address="A", tx_sid="dep", amount=10, hop=1, event_id="out", recurse=True):
    return Deposit(
        address=address, tx_sid=tx_sid, partition_date=DAY,
        block_number=1, tx_index=0, pair_index=0, block_timestamp=0, amount=Fraction(amount),
        hop=hop, event_id=event_id, recurse=recurse,
    )


@pytest.fixture
def stub(monkeypatch):
    """Replace the DB-backed collaborators with lookup tables.

    payers: tx_sid -> [(payer, weight)], shares split proportionally.
    sources: payer -> [(tx_sid, weight)], the deposits that funded that
    payer's spend, again split proportionally. rows: passbook lengths, an
    address longer than the caller's cap reads back as None."""
    def _install(payers, sources=None, rows=None):
        sources = sources or {}
        rows = rows or {}

        def fake_attribute_deposit(conn, chain, address, tx_sid, pair_index,
                                   partition_date, token_sid=None):
            weights = payers.get(tx_sid, [])
            total = sum(weight for _, weight in weights)
            return Split(
                [(payer, Fraction(weight, total)) for payer, weight in weights],
                WHOLE_SPEND,
            )

        def fake_fetch_bounded_passbook(conn, chain, address, max_rows, token_sid=None,
                                        until_block=None, until_tx_index=None,
                                        until_pair=0, before_ts=None):
            length = rows.get(address, 1)
            if length > max_rows:
                return None
            # Real entries, because expand covers shortfalls on what it
            # reads; trace_upstream is stubbed and ignores them.
            return [PassbookEntry(0, 0, 0, f"{address}-in", 1, 0, DAY)]

        def fake_attribute_payer_spend(entries, payer, tx_sid, block_number,
                                       tx_index, pair_index, drain):
            # The weights stand for a spend far larger than any amount
            # these tests trace, since the real thing only ever hands back
            # part of what the payer paid out. Scaling is the real code's
            # job, and it divides by this total.
            weights = sources.get(payer, [])
            spent = [(source_tx, weight * WHOLE_SPEND) for source_tx, weight in weights]
            return (
                [AttributedSource(source_tx, DAY, 0, 0, 0, 0, amount)
                 for source_tx, amount in spent],
                sum(amount for _, amount in spent) or WHOLE_SPEND,
            )

        monkeypatch.setattr(inbound, "attribute_deposit", fake_attribute_deposit)
        monkeypatch.setattr(inbound, "fetch_bounded_passbook", fake_fetch_bounded_passbook)
        monkeypatch.setattr(inbound, "attribute_payer_spend", fake_attribute_payer_spend)
    return _install


def test_seed_deposits_from_outflows_and_residuals(make_entry):
    # one outflow funded by two deposits, plus two leftover lots: the
    # untouched one recurses, the partly spent one does not
    outflow = make_entry(9, -5)
    window = WindowAttribution(
        outflows=[(outflow, [
            AttributedSource("tx0", DAY, 0, 0, 0, 0, 3),
            AttributedSource("tx1", DAY, 1, 0, 0, 100, 2),
        ])],
        final_queue=[
            QueueLot("tx1", DAY, 1, 0, 0, 100, 5, 3),
            QueueLot("tx2", DAY, 2, 0, 0, 200, 4, 4),
        ],
    )
    roots = seed_deposits(window, "A", window_start_ts=0)

    assert [(d.tx_sid, d.amount, d.event_id, d.recurse) for d in roots] == [
        ("tx0", Fraction(3), "tx9", True),
        ("tx1", Fraction(2), "tx9", True),
        ("tx1", Fraction(3), "tx1", False),   # partly spent, one layer only
        ("tx2", Fraction(4), "tx2", True),    # untouched, traced upstream
    ]
    assert all(d.address == "A" and d.hop == 1 for d in roots)


def test_seed_deposits_drops_pre_window_lots(make_entry):
    window = WindowAttribution(
        outflows=[],
        final_queue=[QueueLot("tx0", DAY, 0, 0, 0, 100, 4, 4)],
    )
    assert seed_deposits(window, "A", window_start_ts=200) == []


def test_expand_one_hop_splits_proportionally(stub):
    stub(payers={"dep": [("B", 3), ("C", 1)]})
    edges = expand(CONN, CHAIN, [deposit(amount=8)], drain_fifo, NO_LABELS, Limits(max_in_hops=1))

    assert edges == [
        Edge("out", 1, "B", "A", Fraction(6), "dep", DAY, 0, STOP_HOP_LIMIT),
        Edge("out", 1, "C", "A", Fraction(2), "dep", DAY, 0, STOP_HOP_LIMIT),
    ]


def test_expand_mint_deposit_points_at_the_mint_node(stub):
    stub(payers={"dep": []})
    edges = expand(CONN, CHAIN, [deposit(amount=50)], drain_fifo, NO_LABELS)

    assert edges == [Edge("out", 1, MINT, "A", Fraction(50), "dep", DAY, 0, STOP_MINT)]


def test_expand_covered_shortfall_points_at_the_unrecorded_node(stub):
    # room for three hops, but money nobody is recorded as having sent
    # ends the chain wherever it appears
    stub(payers={})
    tx_sid = unrecorded_tx_sid(1, 0, 0)
    edges = expand(CONN, CHAIN, [deposit(tx_sid=tx_sid, amount=6)], drain_fifo, NO_LABELS,
                   Limits(max_in_hops=3))

    assert edges == [
        Edge("out", 1, UNRECORDED, "A", Fraction(6), tx_sid, DAY, 0, STOP_UNRECORDED)
    ]


def test_expand_does_not_open_a_covered_shortfall(stub, monkeypatch):
    # there is no transfer behind it to look up, so asking would be a
    # query for a transaction that does not exist
    stub(payers={})

    def fail(*args, **kwargs):
        raise AssertionError("an unrecorded deposit has no transfer to open")

    monkeypatch.setattr(inbound, "attribute_deposit", fail)
    edges = expand(CONN, CHAIN, [deposit(tx_sid=unrecorded_tx_sid(1, 0, 0))], drain_fifo, NO_LABELS)

    assert [(edge.src, edge.stop) for edge in edges] == [(UNRECORDED, STOP_UNRECORDED)]


def test_expand_second_hop_scales_through_the_payer(stub):
    # B paid 6 of A's deposit; B's own spend was funded 1:1 by two deposits,
    # so each upstream payer of B carries 3
    stub(
        payers={"dep": [("B", 1)], "b1": [("X", 1)], "b2": [("Y", 1)]},
        sources={"B": [("b1", 1), ("b2", 1)]},
    )
    edges = expand(CONN, CHAIN, [deposit(amount=6)], drain_fifo, NO_LABELS, Limits(max_in_hops=2))

    assert edges == [
        Edge("out", 1, "B", "A", Fraction(6), "dep", DAY, 0),
        Edge("out", 2, "X", "B", Fraction(3), "b1", DAY, 0, STOP_HOP_LIMIT),
        Edge("out", 2, "Y", "B", Fraction(3), "b2", DAY, 0, STOP_HOP_LIMIT),
    ]
    assert verify_conservation(edges) == []


def test_expand_keeps_the_event_id_all_the_way_up(stub):
    stub(payers={"dep": [("B", 1)], "b1": [("X", 1)]}, sources={"B": [("b1", 1)]})
    edges = expand(CONN, CHAIN, [deposit(event_id="ev", amount=4)], drain_fifo, NO_LABELS, Limits(max_in_hops=2))

    assert {edge.event_id for edge in edges} == {"ev"}


def test_expand_stops_below_the_amount_threshold(stub):
    # C's share is 1, under the threshold: drawn but not followed
    stub(payers={"dep": [("B", 9), ("C", 1)], "b1": [("X", 1)]},
         sources={"B": [("b1", 1)], "C": [("c1", 1)]})
    edges = expand(CONN, CHAIN, [deposit(amount=10)], drain_fifo, NO_LABELS, Limits(max_in_hops=3, min_amount=2))

    assert [(e.src, e.dst, e.amount, e.stop) for e in edges] == [
        ("B", "A", Fraction(9), None),
        ("C", "A", Fraction(1), STOP_BELOW_THRESHOLD),
        ("X", "B", Fraction(9), None),
    ]


def test_expand_blames_the_hop_limit_for_a_whole_layer(stub):
    # at the limit both payers stop whatever their share is, so the small
    # one is not singled out as the one below the threshold
    stub(payers={"dep": [("B", 9), ("C", 1)]},
         sources={"B": [("b1", 1)], "C": [("c1", 1)]})
    edges = expand(CONN, CHAIN, [deposit(amount=10)], drain_fifo, NO_LABELS, Limits(max_in_hops=1, min_amount=2))

    assert [(e.src, e.stop) for e in edges] == [
        ("B", STOP_HOP_LIMIT),
        ("C", STOP_HOP_LIMIT),
    ]


def test_expand_blames_the_hop_limit_for_a_residual_too(stub):
    # a partly spent residual at the limit would have stopped there anyway,
    # so saying so tells it apart from nothing
    stub(payers={"dep": [("B", 1)]}, sources={"B": [("b1", 1)]})
    edges = expand(CONN, CHAIN, [deposit(recurse=False)], drain_fifo, NO_LABELS, Limits(max_in_hops=1))

    assert [(e.src, e.stop) for e in edges] == [("B", STOP_HOP_LIMIT)]


def test_expand_stops_at_a_high_traffic_address(stub):
    stub(payers={"dep": [("B", 1)]}, sources={"B": [("b1", 1)]},
         rows={"B": 500})
    edges = expand(CONN, CHAIN, [deposit()], drain_fifo, NO_LABELS, Limits(max_in_hops=3, max_passbook_rows=100))

    assert [(e.src, e.stop) for e in edges] == [("B", STOP_HIGH_TRAFFIC)]


def test_expand_follows_a_payer_sitting_exactly_on_the_cap(stub):
    # the cap is what may still be read, so a passbook of exactly that
    # length is followed, not turned down
    stub(payers={"dep": [("B", 1)], "b1": [("X", 1)]}, sources={"B": [("b1", 1)]},
         rows={"B": 100})
    edges = expand(CONN, CHAIN, [deposit()], drain_fifo, NO_LABELS, Limits(max_in_hops=2, max_passbook_rows=100))

    assert [(e.hop, e.src, e.stop) for e in edges] == [
        (1, "B", None),
        (2, "X", STOP_HOP_LIMIT),
    ]


def test_expand_draws_a_partly_spent_residual_one_layer_only(stub):
    stub(payers={"dep": [("B", 1)]}, sources={"B": [("b1", 1)]})
    edges = expand(CONN, CHAIN, [deposit(recurse=False)], drain_fifo, NO_LABELS, Limits(max_in_hops=3))

    assert [(e.src, e.dst, e.stop) for e in edges] == [("B", "A", STOP_SPENT_RESIDUAL)]


def test_expand_walks_breadth_first(stub):
    # two roots, each two hops deep: hop 1 edges come before hop 2 edges
    stub(
        payers={"d1": [("B", 1)], "d2": [("C", 1)], "b1": [("X", 1)], "c1": [("Y", 1)]},
        sources={"B": [("b1", 1)], "C": [("c1", 1)]},
    )
    roots = [deposit(tx_sid="d1", amount=2), deposit(tx_sid="d2", amount=2)]
    edges = expand(CONN, CHAIN, roots, drain_fifo, NO_LABELS, Limits(max_in_hops=2))

    assert [edge.hop for edge in edges] == [1, 1, 2, 2]


def test_expand_default_limits_stop_at_one_hop(stub):
    stub(
        payers={"dep": [("B", 1)], "b1": [("C", 1)]},
        sources={"B": [("b1", 1)]},
    )
    edges = expand(CONN, CHAIN, [deposit(amount=1)], drain_fifo, NO_LABELS)

    assert [(e.hop, e.src, e.stop) for e in edges] == [(1, "B", STOP_HOP_LIMIT)]


def test_expand_draws_nothing_when_the_hop_limit_is_zero(stub):
    # no inbound side asked for, so not even one layer of stopped edges
    stub(payers={"dep": [("B", 1)]})
    assert expand(CONN, CHAIN, [deposit()], drain_fifo, NO_LABELS, Limits(max_in_hops=0)) == []
