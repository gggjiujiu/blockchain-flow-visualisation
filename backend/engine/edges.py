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
BURN = "burn"
UNRECORDED = "unrecorded"

STOP_HOP_LIMIT = "hop limit"
STOP_BELOW_THRESHOLD = "below threshold"
STOP_HIGH_TRAFFIC = "high-traffic address"
STOP_CONCEPT = "stopping concept"


def unrecorded_tx_sid(block_number: int, tx_index: int, pair_index: int) -> str:
    """Name the synthetic deposit that covers a shortfall at that transfer.

    A lot is identified by (tx_sid, pair_index), and a synthetic deposit
    borrows the position of the outflow it covers, so the name is what
    keeps it apart from the outflow and from every other synthetic one."""
    return f"{UNRECORDED}_{block_number}_{tx_index}_{pair_index}"


def is_unrecorded(tx_sid: str) -> bool:
    """Whether a passbook row is one of those synthetic deposits. There is
    no transaction to open behind it and no payer to find."""
    return tx_sid.startswith(f"{UNRECORDED}_")


@dataclass(frozen=True)
class Limits:
    """Where expansion stops.

    max_in_hops / max_out_hops: how far each side goes, 1 being the seed's
    own payers on the left and its own recipients on the right. 0 leaves
    that side out of the picture entirely.
    min_amount: an edge carrying less than this is not followed; 0 keeps
    everything.
    max_passbook_rows: a counterparty whose passbook is longer than this
    is left as a terminal node instead of being replayed."""
    max_in_hops: int = 1
    max_out_hops: int = 1
    min_amount: Fraction | int = 0
    max_passbook_rows: int = 100_000


@dataclass(frozen=True)
class Edge:
    """One Sankey band: `amount` flowed from src to dst, as part of the
    causal chain of event_id. src sits one hop further from the seed than
    dst; a src of MINT is newly minted money with no payer behind it, and
    a src of UNRECORDED is money the data never records arriving.
    via_tx is the deposit that carried the money into dst, and
    partition_date/block_timestamp are when it happened. stop says why the
    outer end was not followed, None when it was: that is src going
    upstream, where the question is who funded it, and dst going
    downstream, where the question is where it went next."""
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
    """Check that no address in the picture passed on more than it received.

    For one event and hop, an address has edges going out and edges coming
    in, and what the two sides must add up to depends on the side of the
    picture it sits on. Upstream, every unit an address passed on was
    accounted for by asking who funded it, so the two sides must match
    exactly. Downstream, an address keeps what it did not spend by the
    window's end and loses a little to fees, so it may pass on less than
    it received; only passing on more is impossible.

    Upstream, a stopped edge is left out of the outgoing side, nobody went
    looking behind its source. Returns one message per mismatch, empty
    when the edge list holds up. The seed is skipped: what it paid out is
    an outflow, not an edge."""
    passed_on: dict[tuple[str, int, str], Fraction] = {}
    received: dict[tuple[str, int, str], Fraction] = {}
    for edge in edges:
        # Upstream, a stop marks the source itself as unexplored: nobody
        # looked for what funded it, so it needs no incoming side to match.
        # Downstream, the stop is about the far end instead, and the
        # source's own paying out still counts.
        if edge.stop is None or edge.hop <= 0:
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
        leaked = out > into if hop < 0 else out != into
        if leaked:
            messages.append(
                f"{event_id} hop {hop} {address}: received {into}, passed on {out}"
            )
    return messages
