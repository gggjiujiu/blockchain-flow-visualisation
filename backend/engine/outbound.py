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

from dataclasses import dataclass
from datetime import date
from fractions import Fraction

import duckdb

from backend.chains import ChainInfo
from backend.engine.balance import cover_shortfalls
from backend.engine.counterparties import Split, attribute_spend, take
from backend.engine.datasource import PassbookEntry, fetch_bounded_passbook
from backend.engine.edges import (
    BURN,
    STOP_BELOW_THRESHOLD,
    STOP_CONCEPT,
    STOP_HIGH_TRAFFIC,
    STOP_HOP_LIMIT,
    Edge,
    Limits,
)
from backend.engine.hops import attribute_recipient_deposit, scale_trail
from backend.engine.queue_replay import Drain, WindowAttribution
from backend.labels.services import Labels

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
    labels: Labels,
    limits: Limits = Limits(),
    before_ts: int | None = None,
    token_sid: str | None = None,
) -> list[Edge]:
    """Split every spend among its recipients, hop by hop, until the limits
    or the window's end stop it. before_ts is that end, the point past
    which a recipient's passbook is not read.

    Breadth first, a hop at a time, and each hop in two passes: every
    spend is opened before any is expanded, which leaves the whole hop's
    recipients known at one point. Two things are silently not drawn,
    both of them money that reached no address: the fee, which is the gap
    between a spend and the edges it produced, and whatever a recipient
    still held when the window ended. A spend whose outputs were all
    change therefore produces no edge at all.

    Who received a transfer is asked once per transfer rather than once
    per spend: the answer does not depend on how much is being traced,
    and haircut sends the same transfer back here once per event that
    reached it."""
    if limits.max_out_hops <= 0:
        return []

    edges: list[Edge] = []
    layer = list(roots)
    recipients_of: dict[tuple[str, str, int], Split] = {}
    forwarding_of: dict[tuple[str, str, int], _Forwarding | None] = {}

    while layer:
        next_layer: list[Spend] = []
        opened = _open_layer(conn, chain, layer, recipients_of, token_sid)
        labels.prefetch(_worth_asking(opened, limits))

        for spend, recipients in opened:
            if not recipients and not chain.netted:
                # Nobody received it on a chain that names every recipient,
                # so the transfer burned the money, the mirror of a mint. On
                # a netted chain the same emptiness is just the fee.
                edges.append(_edge(spend, BURN, spend.amount, STOP_BURN))
                continue

            for recipient, share in recipients:
                stop = _stop_reason(spend, share, limits)
                if stop is None:
                    label = labels.get(recipient)
                    if label is not None and label.stops:
                        stop = STOP_CONCEPT

                forwarding = None
                if stop is None:
                    deposit = (recipient, spend.tx_sid, spend.pair_index)
                    if deposit not in forwarding_of:
                        forwarding_of[deposit] = _recipient_forwarding(
                            conn, chain, recipient, spend, drain, limits,
                            before_ts, token_sid,
                        )
                    forwarding = forwarding_of[deposit]
                    if forwarding is None:
                        stop = STOP_HIGH_TRAFFIC

                edges.append(_edge(spend, recipient, share, stop))
                if forwarding is None:
                    continue
                trail = scale_trail(forwarding.taken, recipient, spend.tx_sid,
                                    share, forwarding.total_deposit)
                next_layer += [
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
        layer = next_layer
    return edges


def _worth_asking(
    opened: list[tuple[Spend, list[tuple[str, Fraction]]]],
    limits: Limits,
) -> list[str]:
    """The recipients of one hop that would be followed, and so the only
    ones a label can change anything for.

    A recipient the free checks already stopped ends up with a stopped
    edge whatever its label says, so asking about it buys nothing."""
    recipients = []
    for spend, of_spend in opened:
        for recipient, share in of_spend:
            if _stop_reason(spend, share, limits) is None:
                recipients.append(recipient)
    return recipients


def _open_layer(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    layer: list[Spend],
    recipients_of: dict[tuple[str, str, int], Split],
    token_sid: str | None,
) -> list[tuple[Spend, list[tuple[str, Fraction]]]]:
    """Every spend in one hop, paired with who received it and how much of
    this spend each of them accounts for.

    Opening is the reading half of the work and answers nothing about how
    far to go, so doing it for a whole hop first costs nothing and leaves
    every address of that hop known at one point."""
    opened = []
    for spend in layer:
        transfer = (spend.address, spend.tx_sid, spend.pair_index)
        if transfer not in recipients_of:
            recipients_of[transfer] = attribute_spend(
                conn, chain, spend.address, spend.tx_sid,
                spend.pair_index, spend.partition_date, token_sid,
            )
        opened.append((spend, take(recipients_of[transfer], spend.amount)))
    return opened


@dataclass(frozen=True)
class _Forwarding:
    """Where a recipient's whole deposit went next, before it is cut down
    to the portion any one event traced."""
    taken: list[tuple[PassbookEntry, int]]
    total_deposit: int


def _recipient_forwarding(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    recipient: str,
    spend: Spend,
    drain: Drain,
    limits: Limits,
    before_ts: int | None,
    token_sid: str | None,
) -> _Forwarding | None:
    """Where the recipient took this deposit next, None when its passbook
    is too long to replay."""
    # Not bounded by this spend's position the way the inbound side's read
    # is: the replay has to start where the recipient's balance was last
    # zero, and run to the window's end.
    entries = fetch_bounded_passbook(
        conn, chain, recipient, limits.max_passbook_rows,
        token_sid, before_ts=before_ts,
    )
    if entries is None:
        return None
    # A recipient can spend money its passbook never records receiving,
    # which would strand the replay. That money is not ours, so it draws
    # no edge.
    taken, total_deposit = attribute_recipient_deposit(
        cover_shortfalls(entries), recipient, spend.tx_sid, spend.block_number,
        spend.tx_index, spend.pair_index, drain,
    )
    return _Forwarding(taken, total_deposit)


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
