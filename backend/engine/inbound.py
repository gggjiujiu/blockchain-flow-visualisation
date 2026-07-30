"""Inbound orchestrator: walk the funding chain upstream, hop by hop, and
produce the edge list a Sankey is drawn from.

- The seed's own level comes from one window replay: the deposits that
  funded each in-window outflow, plus the residual deposits no outflow
  spent.
- Every level after that is the same move: open a deposit, split it among
  the payers who funded it (one edge each), then trace each payer's own
  spend in that transaction back to the deposits that funded them, which
  are the next level's deposits to open.
- Expansion stops at a mint, at the hop limit, below the amount
  threshold, or at a high-traffic address too costly to replay. The
  reason is recorded on the edge that was not followed.
- Amounts are exact Fractions all the way; nothing is rounded here.
"""

import argparse
import json
from collections import deque
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from pathlib import Path

import duckdb

from backend import chains, db
from backend.chains import ChainInfo
from backend.engine.balance import find_replay_start, running_balance
from backend.engine.counterparties import attribute_deposit
from backend.engine.datasource import PassbookEntry, fetch_bounded_passbook, fetch_passbook
from backend.engine.hops import trace_spend
from backend.engine.queue_replay import (
    WindowAttribution,
    attribute_window,
    harvest_residuals,
    verify_window,
)
from backend.timeutil import utc_time, window_bounds

MINT = "mint"

STOP_MINT = "mint"
STOP_HOP_LIMIT = "hop limit"
STOP_BELOW_THRESHOLD = "below threshold"
STOP_HIGH_TRAFFIC = "high-traffic address"
STOP_SPENT_RESIDUAL = "partly spent residual, upstream already drawn"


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
    block_timestamp: int
    amount: Fraction
    hop: int
    event_id: str
    recurse: bool = True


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
    limits: Limits = Limits(),
    token_sid: str | None = None,
) -> list[Edge]:
    """Open every deposit, hop by hop, until the limits stop it.

    Breadth first: every deposit at one hop is opened before the next hop
    starts."""
    edges: list[Edge] = []
    pending = deque(roots)

    while pending:
        deposit = pending.popleft()
        payers = attribute_deposit(
            conn, chain, deposit.address, deposit.tx_sid,
            deposit.partition_date, deposit.amount,
        )
        if not payers:
            edges.append(_edge(deposit, MINT, deposit.amount, STOP_MINT))
            continue

        for payer, share in payers:
            stop = _stop_reason(deposit, share, limits)
            entries = None
            if stop is None:
                # One bounded read answers both questions: too big to
                # follow, or here is the passbook to replay.
                entries = fetch_bounded_passbook(
                    conn, payer, limits.max_passbook_rows, token_sid,
                    until_block=deposit.block_number,
                    until_tx_index=deposit.tx_index,
                )
                if entries is None:
                    stop = STOP_HIGH_TRAFFIC

            edges.append(_edge(deposit, payer, share, stop))
            if entries is None:
                continue
            sources = trace_spend(
                entries, payer, deposit.tx_sid, deposit.block_number,
                deposit.tx_index, share,
            )
            pending += [
                Deposit(
                    address=payer,
                    tx_sid=source.tx_sid,
                    partition_date=source.partition_date,
                    block_number=source.block_number,
                    tx_index=source.tx_index,
                    block_timestamp=source.block_timestamp,
                    amount=source.amount,
                    hop=deposit.hop + 1,
                    event_id=deposit.event_id,
                )
                for source in sources
            ]
    return edges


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
    checks that need no data, so an edge stopped here costs no query."""
    if not deposit.recurse:
        return STOP_SPENT_RESIDUAL
    if share < limits.min_amount:
        return STOP_BELOW_THRESHOLD
    if deposit.hop >= limits.max_hops:
        return STOP_HOP_LIMIT
    return None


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


def replay_seed_window(
    conn: duckdb.DuckDBPyConnection,
    seed_address: str,
    window_start_ts: int,
    before_ts: int | None = None,
    token_sid: str | None = None,
) -> tuple[list[PassbookEntry], WindowAttribution]:
    """Read the seed's passbook and replay its window. The passbook comes
    back too, verify_window needs it to reconcile the deposits."""
    entries = fetch_passbook(conn, seed_address, token_sid, before_ts)
    balances = running_balance(seed_address, entries)
    replay_start = find_replay_start(entries, balances, window_start_ts)
    return entries, attribute_window(entries, replay_start, window_start_ts)


def build_inbound(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    seed_address: str,
    window_start_ts: int,
    before_ts: int | None = None,
    token_sid: str | None = None,
    limits: Limits = Limits(),
) -> list[Edge]:
    """The whole inbound side of one query: replay the seed's window, then
    follow every explained event upstream. before_ts is the window end
    (exclusive), None meaning the end of the data."""
    _, window = replay_seed_window(
        conn, seed_address, window_start_ts, before_ts, token_sid
    )
    roots = seed_deposits(window, seed_address, window_start_ts)
    return expand(conn, chain, roots, limits, token_sid)


def print_edges(edges: list[Edge]) -> None:
    """Group the edge list by explained event, in hop order within each."""
    print(f"Edges: {len(edges)}")
    seen_events: list[str] = []
    for edge in edges:
        if edge.event_id not in seen_events:
            seen_events.append(edge.event_id)

    for event_id in seen_events:
        own = [edge for edge in edges if edge.event_id == event_id]
        print(f"\nevent {event_id} ({len(own)} edges)")
        for edge in sorted(own, key=lambda e: e.hop):
            stop = f"  [{edge.stop}]" if edge.stop else ""
            print(f"  hop {edge.hop}  {edge.src} -> {edge.dst}  "
                  f"{edge.amount} ({float(edge.amount):.4f})  "
                  f"via {edge.via_tx} ({utc_time(edge.block_timestamp)}){stop}")


def main() -> None:
    """Usage:
      python -m backend.engine.inbound ADDR --chain bitcoin \\
          --window-start 2009-01-10 --window-end 2009-01-20 --max-hops 2
    """
    parser = argparse.ArgumentParser(
        description="Trace a seed address's in-window money upstream and print the edge list"
    )
    parser.add_argument("address", help="seed address_sid as stored in the ledger")
    parser.add_argument("--chain", required=True, help="chain id, e.g. bitcoin")
    parser.add_argument("--window-start", type=date.fromisoformat, required=True,
                        help="window start date (UTC, inclusive)")
    parser.add_argument("--window-end", type=date.fromisoformat, default=None,
                        help="window end date (UTC, inclusive); defaults to the end of the data")
    parser.add_argument("--max-hops", type=int, default=Limits.max_hops,
                        help="how far upstream to go (default %(default)s)")
    parser.add_argument("--min-amount", type=Fraction, default=Limits.min_amount,
                        help="drop edges below this amount (default %(default)s, no pruning)")
    parser.add_argument("--max-passbook-rows", type=int, default=Limits.max_passbook_rows,
                        help="treat a longer passbook as a high-traffic address"
                             " (default %(default)s)")
    parser.add_argument("--token", default=None, help="token_sid filter (multi-token chains)")
    parser.add_argument("--json", default=None, metavar="PATH",
                        help="also write the Sankey graph (nodes and links) to this file")
    args = parser.parse_args()

    window_start_ts, before_ts = window_bounds(args.window_start, args.window_end)
    limits = Limits(args.max_hops, args.min_amount, args.max_passbook_rows)
    chain = chains.get(args.chain)

    with db.connect(read_only=True) as conn:
        entries, window = replay_seed_window(
            conn, args.address, window_start_ts, before_ts, args.token
        )
        roots = seed_deposits(window, args.address, window_start_ts)
        edges = expand(conn, chain, roots, limits, args.token)

    print_edges(edges)

    unaccounted = verify_window(entries, window_start_ts, window)
    print(f"\nIn-window deposits accounted for: "
          f"{'yes' if not unaccounted else str(len(unaccounted)) + ' do not add up'}")
    for message in unaccounted:
        print(f"  {message}")

    mismatches = verify_conservation(edges)
    print(f"Conservation: {'ok' if not mismatches else str(len(mismatches)) + ' mismatches'}")
    for message in mismatches:
        print(f"  {message}")

    if args.json is not None:
        # Imported here: the assembler reads this module's Edge, so a
        # top-level import would be a cycle.
        from backend.sankey.assemble import assemble, to_dict

        graph = assemble(edges)
        path = Path(args.json)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(to_dict(graph), indent=2))
        print(f"\nWrote {path}: {len(graph.nodes)} nodes, {len(graph.links)} links")


if __name__ == "__main__":
    main()
