from datetime import date
from fractions import Fraction

from backend.engine.edges import MINT, STOP_HOP_LIMIT, Edge, verify_conservation
from backend.engine.inbound import STOP_MINT

DAY = date(2009, 1, 1)


def test_verify_conservation_reports_a_leak():
    # B received 4 but passed on 6, the chain does not balance
    edges = [
        Edge("ev", 1, "B", "A", Fraction(6), "dep", DAY, 0),
        Edge("ev", 2, "X", "B", Fraction(4), "b1", DAY, 0, STOP_HOP_LIMIT),
    ]
    assert verify_conservation(edges) == [
        "ev hop 1 B: received 4, passed on 6",
    ]


def test_verify_conservation_ignores_stopped_edges():
    # nothing was expanded, so no address owes an incoming side
    edges = [
        Edge("ev", 1, "B", "A", Fraction(6), "dep", DAY, 0, STOP_HOP_LIMIT),
        Edge("ev", 1, MINT, "A", Fraction(2), "dep2", DAY, 0, STOP_MINT),
    ]
    assert verify_conservation(edges) == []


def test_verify_conservation_allows_a_downstream_address_to_hold_money_back():
    # R was handed 6 and passed on 4: the other 2 is unspent or the fee
    edges = [
        Edge("ev", 0, "A", "R", Fraction(6), "out", DAY, 0),
        Edge("ev", -1, "R", "T", Fraction(4), "r1", DAY, 0, STOP_HOP_LIMIT),
    ]
    assert verify_conservation(edges) == []


def test_verify_conservation_reports_a_downstream_address_paying_out_too_much():
    # R cannot pass on 7 of the 6 it was handed
    edges = [
        Edge("ev", 0, "A", "R", Fraction(6), "out", DAY, 0),
        Edge("ev", -1, "R", "T", Fraction(7), "r1", DAY, 0, STOP_HOP_LIMIT),
    ]
    assert verify_conservation(edges) == [
        "ev hop -1 R: received 6, passed on 7",
    ]


def test_verify_conservation_separates_events():
    # same two addresses, two events: each chain balances on its own
    edges = [
        Edge("ev1", 1, "B", "A", Fraction(3), "dep1", DAY, 0),
        Edge("ev2", 1, "B", "A", Fraction(5), "dep2", DAY, 0),
        Edge("ev1", 2, "X", "B", Fraction(3), "b1", DAY, 0, STOP_HOP_LIMIT),
        Edge("ev2", 2, "X", "B", Fraction(5), "b2", DAY, 0, STOP_HOP_LIMIT),
    ]
    assert verify_conservation(edges) == []
