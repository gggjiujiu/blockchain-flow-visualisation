"""The edge list both directions produce, and where tracing stops.

- An edge is one band of the picture: an amount that moved from one
  address to another, as part of the causal chain of one explained event.
  Tracing upstream and tracing downstream produce the same kind of edge,
  so whatever consumes the list does not care which side made it.
- Hops count outwards from the seed, which sits at 0: positive going
  upstream, where the money came from, and negative going downstream,
  where it went. An edge always runs from the larger hop to the smaller,
  and its own hop is its source's.
- Limits say where tracing stops, and the reason is recorded on the edge
  that was not followed.
- Amounts are exact Fractions; nothing is rounded here.
"""

from dataclasses import dataclass
from datetime import date
from fractions import Fraction

MINT = "mint"

STOP_HOP_LIMIT = "hop limit"
STOP_BELOW_THRESHOLD = "below threshold"
STOP_HIGH_TRAFFIC = "high-traffic address"


@dataclass(frozen=True)
class Limits:
    """Where expansion stops.

    max_hops: how far upstream to go, 1 being the payers of the seed.
    min_amount: an edge carrying less than this is not followed; 0 keeps
    everything.
    max_passbook_rows: a payer whose passbook is already longer than this
    by the transaction being traced is left as a terminal node instead of
    being replayed."""
    max_hops: int = 3
    min_amount: Fraction | int = 0
    max_passbook_rows: int = 100_000


@dataclass(frozen=True)
class Edge:
    """One Sankey band: `amount` flowed from src to dst, as part of the
    causal chain of event_id. src sits one hop further from the seed than
    dst; a src of MINT is newly minted money with no payer behind it.
    via_tx is the deposit that carried the money into dst, and
    partition_date/block_timestamp are when it happened. stop says why
    src was not expanded further, None when it was."""
    event_id: str
    hop: int
    src: str
    dst: str
    amount: Fraction
    via_tx: str
    partition_date: date
    block_timestamp: int
    stop: str | None = None


def verify_conservation(edges: list[Edge]) -> list[str]:
    """Check that every expanded address passed on exactly what it received.

    For one event and hop, an address has edges going out (what it paid)
    and edges coming in (who funded it), and the two sides must match to
    the last unit. Stopped edges are left out of the outgoing side, nobody
    went looking for their funding. Returns one message per mismatch,
    empty when the edge list balances. The seed is skipped: what it paid
    out is an outflow, not an edge."""
    passed_on: dict[tuple[str, int, str], Fraction] = {}
    received: dict[tuple[str, int, str], Fraction] = {}
    for edge in edges:
        if edge.stop is None:
            key = (edge.event_id, edge.hop, edge.src)
            passed_on[key] = passed_on.get(key, Fraction(0)) + edge.amount
        dst_key = (edge.event_id, edge.hop - 1, edge.dst)
        received[dst_key] = received.get(dst_key, Fraction(0)) + edge.amount

    messages = []
    nodes = sorted(passed_on.keys() | received.keys(), key=lambda k: (k[1], k[0], k[2]))
    for key in nodes:
        event_id, hop, address = key
        if hop == 0:  # the seed, whose outgoing side is not an edge
            continue
        out = passed_on.get(key, Fraction(0))
        into = received.get(key, Fraction(0))
        if out != into:
            messages.append(
                f"{event_id} hop {hop} {address}: received {into}, passed on {out}"
            )
    return messages
