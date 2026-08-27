from datetime import date
from fractions import Fraction
from unittest.mock import MagicMock

import pytest

from backend import chains
from backend.engine import outbound
from backend.engine.counterparties import Split
from backend.engine.datasource import PassbookEntry
from backend.engine.edges import (
    BURN,
    STOP_BELOW_THRESHOLD,
    STOP_HIGH_TRAFFIC,
    STOP_HOP_LIMIT,
    Edge,
    Limits,
)
from backend.engine.hops import DownstreamTrail, SpentPortion
from backend.engine.methods import drain_fifo
from backend.engine.outbound import STOP_BURN, Spend, expand, seed_spends
from backend.engine.queue_replay import AttributedSource, QueueLot, WindowAttribution

from tests.engine.conftest import NO_LABELS

DAY = date(2009, 1, 1)
CONN = MagicMock()
CHAIN = chains.get("bitcoin")           # nets a transaction into one row
# What a stubbed spend was worth, big enough that every amount these
# tests follow is a portion of it.
WHOLE_SPEND = 10 ** 6
PER_TRANSFER = chains.get("ethereum")   # keeps every transfer apart


def spend(address="A", tx_sid="out", amount=10, hop=-1, event_id="out"):
    return Spend(
        address=address, tx_sid=tx_sid, partition_date=DAY,
        block_number=1, tx_index=0, pair_index=0, block_timestamp=0, amount=Fraction(amount),
        hop=hop, event_id=event_id,
    )


@pytest.fixture
def stub(monkeypatch):
    """Replace the DB-backed collaborators with lookup tables.

    recipients: tx_sid -> [(recipient, weight)], the spend split
    proportionally, minus `fee`, which reaches nobody.
    onward: recipient -> [(tx_sid, portion)], the later outflows that spent
    what the recipient was handed, each taking that portion of it; what
    the portions leave over is still held at the window's end.
    rows: passbook lengths, an address longer than the caller's cap reads
    back as None."""
    def _install(recipients, onward=None, rows=None, fee_share=0):
        onward = onward or {}
        rows = rows or {}

        def fake_attribute_spend(conn, chain, address, tx_sid, pair_index,
                                 partition_date, token_sid=None):
            # A fee is a share of the spend that reaches no address, which
            # is why the shares add up to less than one rather than to the
            # whole of it.
            weights = recipients.get(tx_sid, [])
            total = sum(weight for _, weight in weights)
            reaching = 1 - fee_share
            return Split(
                [(recipient, Fraction(weight, total) * reaching)
                 for recipient, weight in weights],
                WHOLE_SPEND,
            )

        def fake_fetch_bounded_passbook(conn, chain, address, max_rows, token_sid=None,
                                        until_block=None, until_tx_index=None,
                                        until_pair=0, before_ts=None):
            length = rows.get(address, 1)
            if length > max_rows:
                return None
            # Real entries, because expand covers shortfalls on what it
            # reads; trace_downstream is stubbed and ignores them.
            return [PassbookEntry(0, 0, 0, f"{address}-in", 1, 0, DAY)]

        def fake_trace_downstream(entries, address, tx_sid, block_number, tx_index,
                                  pair_index, contribution, drain):
            spent = [
                SpentPortion(
                    PassbookEntry(block_number=index, tx_index=0, pair_index=0,
                                  tx_sid=out_tx, net=-1,
                                  block_timestamp=index * 100, partition_date=DAY),
                    contribution * Fraction(portion),
                )
                for index, (out_tx, portion) in enumerate(
                    onward.get(address, []), start=10
                )
            ]
            taken = sum((portion.amount for portion in spent), Fraction(0))
            return DownstreamTrail(spent=spent, remaining=contribution - taken)

        monkeypatch.setattr(outbound, "attribute_spend", fake_attribute_spend)
        monkeypatch.setattr(outbound, "fetch_bounded_passbook", fake_fetch_bounded_passbook)
        monkeypatch.setattr(outbound, "trace_downstream", fake_trace_downstream)
    return _install


def test_seed_spends_one_per_in_window_outflow(make_entry):
    # the funding breakdown belongs to the inbound side; what matters here
    # is the whole net spend of each outflow
    window = WindowAttribution(
        outflows=[
            (make_entry(9, -5), [AttributedSource("tx0", DAY, 0, 0, 0, 0, 5)]),
            (make_entry(12, -3), [AttributedSource("tx1", DAY, 1, 0, 0, 100, 3)]),
        ],
        final_queue=[QueueLot("tx2", DAY, 2, 0, 0, 200, 4, 4)],
    )
    spends = seed_spends(window, "A")

    assert [(s.tx_sid, s.amount, s.event_id) for s in spends] == [
        ("tx9", Fraction(5), "tx9"),
        ("tx12", Fraction(3), "tx12"),
    ]
    assert all(s.address == "A" and s.hop == -1 for s in spends)


def test_seed_spends_without_outflows_is_empty():
    # a window that only took money in has nothing to follow onward
    window = WindowAttribution(
        outflows=[],
        final_queue=[QueueLot("tx0", DAY, 0, 0, 0, 100, 4, 4)],
    )
    assert seed_spends(window, "A") == []


def test_expand_one_hop_splits_proportionally(stub):
    stub(recipients={"out": [("R", 3), ("S", 1)]})
    edges = expand(CONN, CHAIN, [spend(amount=8)], drain_fifo, NO_LABELS, Limits(max_out_hops=1))

    assert edges == [
        Edge("out", 0, "A", "R", Fraction(6), "out", DAY, 0, STOP_HOP_LIMIT),
        Edge("out", 0, "A", "S", Fraction(2), "out", DAY, 0, STOP_HOP_LIMIT),
    ]


def test_expand_leaves_the_fee_undrawn(stub):
    # 2 of the 10 spent reached no address, so the edges fall short by that
    stub(recipients={"out": [("R", 1)]}, fee_share=Fraction(1, 5))
    edges = expand(CONN, CHAIN, [spend(amount=10)], drain_fifo, NO_LABELS, Limits(max_out_hops=1))

    assert [(e.dst, e.amount) for e in edges] == [("R", Fraction(8))]


def test_expand_draws_nothing_when_the_outputs_were_all_change(stub):
    # nobody but the spender received anything: the whole spend was the fee
    stub(recipients={"out": []})
    assert expand(CONN, CHAIN, [spend()], drain_fifo, NO_LABELS, Limits(max_out_hops=2)) == []


def test_expand_ends_a_burned_transfer_at_the_burn_node(stub):
    # where every recipient is named, nobody receiving means the transfer
    # burned the money, and the chain ends there
    stub(recipients={"out": []})
    edges = expand(CONN, PER_TRANSFER, [spend(amount=7)], drain_fifo, NO_LABELS,
                   Limits(max_out_hops=2))

    assert edges == [Edge("out", 0, "A", BURN, Fraction(7), "out", DAY, 0, STOP_BURN)]


def test_expand_second_hop_scales_through_the_recipient(stub):
    # R was handed 6 and spent half of it onward, so the next hop carries 3
    stub(
        recipients={"out": [("R", 1)], "r1": [("T", 1)]},
        onward={"R": [("r1", Fraction(1, 2))]},
    )
    edges = expand(CONN, CHAIN, [spend(amount=6)], drain_fifo, NO_LABELS, Limits(max_out_hops=2))

    assert edges == [
        Edge("out", 0, "A", "R", Fraction(6), "out", DAY, 0),
        Edge("out", -1, "R", "T", Fraction(3), "r1", DAY, 1000, STOP_HOP_LIMIT),
    ]


def test_expand_draws_no_edge_for_money_still_held(stub):
    # R spent none of it by the window's end: the edge into R is the last one,
    # and it carries no stop reason, nobody stopped looking
    stub(recipients={"out": [("R", 1)]}, onward={"R": []})
    edges = expand(CONN, CHAIN, [spend(amount=5)], drain_fifo, NO_LABELS, Limits(max_out_hops=3))

    assert [(e.hop, e.src, e.dst, e.stop) for e in edges] == [(0, "A", "R", None)]


def test_expand_stops_below_the_amount_threshold(stub):
    # S's share is 1, under the threshold: drawn but not followed
    stub(recipients={"out": [("R", 9), ("S", 1)], "r1": [("T", 1)]},
         onward={"R": [("r1", 1)], "S": [("s1", 1)]})
    edges = expand(CONN, CHAIN, [spend(amount=10)], drain_fifo, NO_LABELS, Limits(max_out_hops=3, min_amount=2))

    assert [(e.src, e.dst, e.amount, e.stop) for e in edges] == [
        ("A", "R", Fraction(9), None),
        ("A", "S", Fraction(1), STOP_BELOW_THRESHOLD),
        ("R", "T", Fraction(9), None),
    ]


def test_expand_blames_the_hop_limit_for_a_whole_layer(stub):
    # at the limit both recipients stop whatever their share is, so the
    # small one is not singled out as the one below the threshold
    stub(recipients={"out": [("R", 9), ("S", 1)]},
         onward={"R": [("r1", 1)], "S": [("s1", 1)]})
    edges = expand(CONN, CHAIN, [spend(amount=10)], drain_fifo, NO_LABELS, Limits(max_out_hops=1, min_amount=2))

    assert [(e.dst, e.stop) for e in edges] == [
        ("R", STOP_HOP_LIMIT),
        ("S", STOP_HOP_LIMIT),
    ]


def test_expand_stops_at_a_high_traffic_recipient(stub):
    stub(recipients={"out": [("R", 1)]}, onward={"R": [("r1", 1)]},
         rows={"R": 500})
    edges = expand(CONN, CHAIN, [spend()], drain_fifo, NO_LABELS, Limits(max_out_hops=3, max_passbook_rows=100))

    assert [(e.dst, e.stop) for e in edges] == [("R", STOP_HIGH_TRAFFIC)]


def test_expand_walks_breadth_first(stub):
    # two roots, each two hops deep: hop 0 edges come before hop -1 edges
    stub(
        recipients={"o1": [("R", 1)], "o2": [("S", 1)], "r1": [("T", 1)], "s1": [("U", 1)]},
        onward={"R": [("r1", 1)], "S": [("s1", 1)]},
    )
    roots = [spend(tx_sid="o1", amount=2), spend(tx_sid="o2", amount=2)]
    edges = expand(CONN, CHAIN, roots, drain_fifo, NO_LABELS, Limits(max_out_hops=2))

    assert [edge.hop for edge in edges] == [0, 0, -1, -1]


def test_expand_default_limits_stop_at_one_hop(stub):
    stub(recipients={"out": [("R", 1)], "r1": [("T", 1)]}, onward={"R": [("r1", 1)]})
    edges = expand(CONN, CHAIN, [spend(amount=1)], drain_fifo, NO_LABELS)

    assert [(e.hop, e.dst, e.stop) for e in edges] == [(0, "R", STOP_HOP_LIMIT)]


def test_expand_draws_nothing_when_the_hop_limit_is_zero(stub):
    # no outbound side asked for, so not even one layer of stopped edges
    stub(recipients={"out": [("R", 1)]})
    assert expand(CONN, CHAIN, [spend()], drain_fifo, NO_LABELS, Limits(max_out_hops=0)) == []
