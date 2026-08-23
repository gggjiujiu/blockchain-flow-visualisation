"""Outbound: follow the money the seed spent, hop by hop, into an edge list.

- The seed's own level comes from the same window replay the inbound side
  uses: every outflow inside the window is a spend whose destination is
  the question.
- An outflow and its funding chain share one event id, so highlighting a
  band lights the whole story: where the money came from, and where it
  went.
- Tracing stops at the window's end. Money a recipient has not spent by
  then simply has no edge, which is why a recipient can be the end of a
  chain without any stop reason on the edge that reached it.
- A transfer that burned the money has no recipient to draw, so it ends
  at the burn node, the mirror of the mint the inbound side draws.
"""

from collections import deque
from dataclasses import dataclass
from datetime import date
from fractions import Fraction

import duckdb

from backend.chains import ChainInfo
from backend.engine.balance import cover_shortfalls
from backend.engine.counterparties import attribute_spend, take
from backend.engine.datasource import fetch_bounded_passbook
from backend.engine.edges import (
    BURN,
    STOP_BELOW_THRESHOLD,
    STOP_HIGH_TRAFFIC,
    STOP_HOP_LIMIT,
    Edge,
    Limits,
)
from backend.engine.hops import trace_downstream
from backend.engine.queue_replay import Drain, WindowAttribution

STOP_BURN = "burn"


@dataclass(frozen=True)
class Spend:
    """A spend waiting to be split: `amount` of what `address` paid out in
    this transaction, and who received it is the question.

    hop is the level of the recipients this spend will produce (-1 for the
    seed's own recipients), matching how a Deposit names the level of the
    payers it produces. The spending address itself therefore sits one hop
    closer to the seed than that. event_id is the explained event, always
    the in-window outflow this chain started from."""
    address: str
    tx_sid: str
    partition_date: date
    block_number: int
    tx_index: int
    pair_index: int
    block_timestamp: int
    amount: Fraction
    hop: int
    event_id: str


def seed_spends(window: WindowAttribution, seed_address: str) -> list[Spend]:
    """Turn one window replay into the spends to split at the seed.

    One per in-window outflow, carrying its whole net spend: where that
    money went is what this side explains. The replay only reports
    outflows inside the window, so no filtering is needed here. The
    funding breakdown riding along with each outflow is the inbound
    side's business."""
    return [
        Spend(
            address=seed_address,
            tx_sid=outflow.tx_sid,
            partition_date=outflow.partition_date,
            block_number=outflow.block_number,
            tx_index=outflow.tx_index,
            pair_index=outflow.pair_index,
            block_timestamp=outflow.block_timestamp,
            amount=Fraction(-outflow.net),
            hop=-1,
            event_id=outflow.tx_sid,
        )
        for outflow, _ in window.outflows
    ]


def expand(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    roots: list[Spend],
    drain: Drain,
    limits: Limits = Limits(),
    before_ts: int | None = None,
    token_sid: str | None = None,
) -> list[Edge]:
    """Split every spend among its recipients, hop by hop, until the limits
    or the window's end stop it. before_ts is that end, the point past
    which a recipient's passbook is not read.

    Breadth first: every spend at one hop is split before the next hop
    starts. Two things are silently not drawn, both of them money that
    reached no address: the fee, which is the gap between a spend and the
    edges it produced, and whatever a recipient still held when the window
    ended. A spend whose outputs were all change therefore produces no
    edge at all."""
    if limits.max_out_hops <= 0:
        return []

    edges: list[Edge] = []
    pending = deque(roots)

    while pending:
        spend = pending.popleft()
        recipients = take(
            attribute_spend(conn, chain, spend.address, spend.tx_sid,
                            spend.pair_index, spend.partition_date, token_sid),
            spend.amount,
        )
        if not recipients and not chain.netted:
            # Nobody received it and the chain names every recipient, so the
            # transfer burned the money: the mirror of a mint, and the end
            # of the chain. On a netted chain the same emptiness means the
            # whole spend was the fee, which reached no address to draw.
            edges.append(_edge(spend, BURN, spend.amount, STOP_BURN))
            continue

        for recipient, share in recipients:
            stop = _stop_reason(spend, share, limits)
            entries = None
            if stop is None:
                # The replay has to start where the recipient's balance was
                # last zero, so this read is not bounded by the deposit's
                # position the way the inbound side's is.
                entries = fetch_bounded_passbook(
                    conn, chain, recipient, limits.max_passbook_rows, token_sid,
                    before_ts=before_ts,
                )
                if entries is None:
                    stop = STOP_HIGH_TRAFFIC
                else:
                    # A recipient can spend money its own passbook never
                    # records receiving, which would strand the replay. It
                    # draws no edge here: the question on this side is where
                    # our money went, and that money is not ours.
                    entries = cover_shortfalls(entries)

            edges.append(_edge(spend, recipient, share, stop))
            if entries is None:
                continue
            trail = trace_downstream(
                entries, recipient, spend.tx_sid, spend.block_number,
                spend.tx_index, spend.pair_index, share, drain,
            )
            pending += [
                Spend(
                    address=recipient,
                    tx_sid=portion.outflow.tx_sid,
                    partition_date=portion.outflow.partition_date,
                    block_number=portion.outflow.block_number,
                    tx_index=portion.outflow.tx_index,
                    pair_index=portion.outflow.pair_index,
                    block_timestamp=portion.outflow.block_timestamp,
                    amount=portion.amount,
                    hop=spend.hop - 1,
                    event_id=spend.event_id,
                )
                for portion in trail.spent
            ]
    return edges


def _edge(spend: Spend, dst: str, amount: Fraction, stop: str | None) -> Edge:
    return Edge(
        event_id=spend.event_id,
        hop=spend.hop + 1,
        src=spend.address,
        dst=dst,
        amount=amount,
        via_tx=spend.tx_sid,
        partition_date=spend.partition_date,
        block_timestamp=spend.block_timestamp,
        stop=stop,
    )


def _stop_reason(spend: Spend, share: Fraction, limits: Limits) -> str | None:
    """Why this recipient is not worth following, None when it is. Only the
    checks that need no data, so an edge stopped here costs no query.

    The hop limit is asked first because at the limit every edge stops
    anyway."""
    if -spend.hop >= limits.max_out_hops:
        return STOP_HOP_LIMIT
    if share < limits.min_amount:
        return STOP_BELOW_THRESHOLD
    return None
