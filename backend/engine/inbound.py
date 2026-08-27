"""Inbound: walk the funding chain upstream, hop by hop, into an edge list.

- The seed's own level comes from one window replay: the deposits that
  funded each in-window outflow, plus the residual deposits no outflow
  spent.
- Every level after that is the same move: open a deposit, split it among
  the payers who funded it (one edge each), then trace each payer's own
  spend in that transaction back to the deposits that funded them, which
  are the next level's deposits to open.
- Expansion stops at a mint, at money the data never records arriving, at
  the hop limit, below the amount threshold, or at a high-traffic address
  too costly to replay. The reason is recorded on the edge that was not
  followed.
"""

from dataclasses import dataclass
from datetime import date
from fractions import Fraction

import duckdb

from backend.chains import ChainInfo
from backend.engine.balance import cover_shortfalls
from backend.engine.counterparties import Split, attribute_deposit, take
from backend.engine.datasource import fetch_bounded_passbook
from backend.engine.edges import (
    MINT,
    STOP_BELOW_THRESHOLD,
    STOP_CONCEPT,
    STOP_HIGH_TRAFFIC,
    STOP_HOP_LIMIT,
    UNRECORDED,
    Edge,
    Limits,
    is_unrecorded,
)
from backend.engine.hops import attribute_payer_spend, scale_sources
from backend.labels.services import Labels
from backend.engine.queue_replay import (
    AttributedSource,
    Drain,
    WindowAttribution,
    harvest_residuals,
)

STOP_MINT = "mint"
STOP_UNRECORDED = "unrecorded"
STOP_SPENT_RESIDUAL = "partly spent residual, upstream already drawn"


@dataclass(frozen=True)
class Deposit:
    """A deposit waiting to be opened: `amount` of what `address` received
    in this transaction, and who funded it is the question.

    hop is the level of the payers this deposit will produce (1 for the
    seed's own payers). event_id is the explained event the resulting
    edges belong to, the tx_sid of either an in-window outflow or an
    in-window deposit. recurse=False marks a partly spent residual, whose
    payers are drawn one layer deep and no further."""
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
    recurse: bool = True


def seed_deposits(
    window: WindowAttribution, seed_address: str, window_start_ts: int
) -> list[Deposit]:
    """Turn one window replay into the deposits to open at the seed.

    Two kinds: money that funded an in-window outflow, whose event is that
    outflow, and money left unspent, whose event is the deposit itself.
    Together they account for every in-window deposit, once each.
    A residual that was partly spent is drawn one layer deep and no
    further, since the outflow chain already drew its upstream."""
    deposits = [
        Deposit(
            address=seed_address,
            tx_sid=source.tx_sid,
            partition_date=source.partition_date,
            block_number=source.block_number,
            tx_index=source.tx_index,
            pair_index=source.pair_index,
            block_timestamp=source.block_timestamp,
            amount=Fraction(source.amount),
            hop=1,
            event_id=outflow.tx_sid,
        )
        for outflow, breakdown in window.outflows
        for source in breakdown
    ]
    deposits += [
        Deposit(
            address=seed_address,
            tx_sid=lot.tx_sid,
            partition_date=lot.partition_date,
            block_number=lot.block_number,
            tx_index=lot.tx_index,
            pair_index=lot.pair_index,
            block_timestamp=lot.block_timestamp,
            amount=Fraction(lot.remaining),
            hop=1,
            event_id=lot.tx_sid,
            recurse=lot.remaining == lot.deposited,
        )
        for lot in harvest_residuals(window.final_queue, window_start_ts)
    ]
    return deposits


def expand(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    roots: list[Deposit],
    drain: Drain,
    labels: Labels,
    limits: Limits = Limits(),
    token_sid: str | None = None,
) -> list[Edge]:
    """Open every deposit, hop by hop, until the limits stop it.

    Breadth first, a hop at a time, and each hop in two passes: every
    deposit is opened before any is expanded, which leaves the whole hop's
    payers known at one point. A hop limit of 0 means no left side at all,
    which is no edges rather than a layer of stopped ones.

    Who paid into a transfer, and what funded that payer's own spend, are
    asked once per transfer rather than once per deposit: neither answer
    depends on how much is being traced, and haircut sends the same
    transfer back here dozens of times."""
    if limits.max_in_hops <= 0:
        return []

    edges: list[Edge] = []
    layer = list(roots)
    payers_of: dict[tuple[str, str, int], Split] = {}
    funding_of: dict[tuple[str, str, int], _Funding | None] = {}

    while layer:
        next_layer: list[Deposit] = []
        opened = _open_layer(conn, chain, layer, payers_of, token_sid)
        labels.prefetch(_worth_asking(opened, limits))

        for deposit, payers in opened:
            if payers is None:
                # Money the passbook only shows being spent. There is no
                # transfer to open and nobody to name as its payer, so it
                # ends here, saying that much and no more.
                edges.append(
                    _edge(deposit, UNRECORDED, deposit.amount, STOP_UNRECORDED)
                )
                continue
            if not payers:
                edges.append(_edge(deposit, MINT, deposit.amount, STOP_MINT))
                continue

            for payer, share in payers:
                stop = _stop_reason(deposit, share, limits)
                if stop is None:
                    label = labels.get(payer)
                    if label is not None and label.stops:
                        stop = STOP_CONCEPT

                funding = None
                if stop is None:
                    spend = (payer, deposit.tx_sid, deposit.pair_index)
                    if spend not in funding_of:
                        funding_of[spend] = _payer_funding(
                            conn, chain, payer, deposit, drain, limits, token_sid
                        )
                    funding = funding_of[spend]
                    if funding is None:
                        stop = STOP_HIGH_TRAFFIC

                edges.append(_edge(deposit, payer, share, stop))
                if funding is None:
                    continue
                sources = scale_sources(funding.sources, payer, deposit.tx_sid,
                                        share, funding.total_outflow)
                next_layer += [
                    Deposit(
                        address=payer,
                        tx_sid=source.tx_sid,
                        partition_date=source.partition_date,
                        block_number=source.block_number,
                        tx_index=source.tx_index,
                        pair_index=source.pair_index,
                        block_timestamp=source.block_timestamp,
                        amount=source.amount,
                        hop=deposit.hop + 1,
                        event_id=deposit.event_id,
                    )
                    for source in sources
                ]
        layer = next_layer
    return edges


def _worth_asking(
    opened: list[tuple[Deposit, list[tuple[str, Fraction]] | None]],
    limits: Limits,
) -> list[str]:
    """The payers of one hop that would be expanded, and so the only ones
    a label can change anything for.

    A payer the free checks already stopped ends up with a stopped edge
    whatever its label says, so asking about it buys nothing."""
    payers = []
    for deposit, of_deposit in opened:
        for payer, share in of_deposit or []:
            if _stop_reason(deposit, share, limits) is None:
                payers.append(payer)
    return payers


def _open_layer(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    layer: list[Deposit],
    payers_of: dict[tuple[str, str, int], Split],
    token_sid: str | None,
) -> list[tuple[Deposit, list[tuple[str, Fraction]] | None]]:
    """Every deposit in one hop, paired with who paid into it and how much
    of this deposit each of them accounts for. None means there is no
    transfer to open: the passbook only ever showed the money being spent.

    Opening is the reading half of the work and answers nothing about how
    far to go, so doing it for a whole hop first costs nothing and leaves
    every address of that hop known at one point."""
    opened = []
    for deposit in layer:
        if is_unrecorded(deposit.tx_sid):
            opened.append((deposit, None))
            continue
        transfer = (deposit.address, deposit.tx_sid, deposit.pair_index)
        if transfer not in payers_of:
            payers_of[transfer] = attribute_deposit(
                conn, chain, deposit.address, deposit.tx_sid,
                deposit.pair_index, deposit.partition_date, token_sid,
            )
        opened.append((deposit, take(payers_of[transfer], deposit.amount)))
    return opened


@dataclass(frozen=True)
class _Funding:
    """What paid for a payer's whole spend in one transfer, before it is
    cut down to the portion any one event traced."""
    sources: list[AttributedSource]
    total_outflow: int


def _payer_funding(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    payer: str,
    deposit: Deposit,
    drain: Drain,
    limits: Limits,
    token_sid: str | None,
) -> _Funding | None:
    """What funded the payer's own spend here, None when its passbook is
    too long to replay."""
    # One bounded read answers both questions: too big to follow, or here
    # is the passbook to replay.
    entries = fetch_bounded_passbook(
        conn, chain, payer, limits.max_passbook_rows, token_sid,
        until_block=deposit.block_number,
        until_tx_index=deposit.tx_index,
        until_pair=deposit.pair_index,
    )
    if entries is None:
        return None
    sources, total_outflow = attribute_payer_spend(
        cover_shortfalls(entries), payer, deposit.tx_sid, deposit.block_number,
        deposit.tx_index, deposit.pair_index, drain,
    )
    return _Funding(sources, total_outflow)


def _edge(deposit: Deposit, src: str, amount: Fraction, stop: str | None) -> Edge:
    return Edge(
        event_id=deposit.event_id,
        hop=deposit.hop,
        src=src,
        dst=deposit.address,
        amount=amount,
        via_tx=deposit.tx_sid,
        partition_date=deposit.partition_date,
        block_timestamp=deposit.block_timestamp,
        stop=stop,
    )


def _stop_reason(deposit: Deposit, share: Fraction, limits: Limits) -> str | None:
    """Why this payer is not worth expanding, None when it is. Only the
    checks that need no data, so an edge stopped here costs no query.

    The hop limit is asked first because at the limit every edge stops
    anyway."""
    if deposit.hop >= limits.max_in_hops:
        return STOP_HOP_LIMIT
    if not deposit.recurse:
        return STOP_SPENT_RESIDUAL
    if share < limits.min_amount:
        return STOP_BELOW_THRESHOLD
    return None
