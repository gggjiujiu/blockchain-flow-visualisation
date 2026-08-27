"""One query, end to end: replay the seed's window, then trace the money.

- The seed's passbook is read and its window replayed once. Everything
  else works from that one replay.
- What comes out is an edge list, plus the built-in checks that it adds
  up. Laying the edges out as a Sankey's nodes and links belongs to
  backend/sankey; the CLI only borrows it to write the --json file the
  front end reads.
"""

import argparse
import json
from datetime import date
from fractions import Fraction
from pathlib import Path

import duckdb

from backend import chains, db
from backend.chains import ChainInfo
from backend.engine.balance import cover_shortfalls, find_replay_start
from backend.engine.datasource import PassbookEntry, fetch_passbook
from backend.engine import inbound, outbound
from backend.engine import methods
from backend.engine.edges import Edge, Limits, verify_conservation
from backend.engine.queue_replay import (
    Drain,
    WindowAttribution,
    attribute_window,
    verify_window,
)
from backend.labels.services import Labels
from backend.timeutil import utc_time, window_bounds


def replay_seed_window(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    seed_address: str,
    window_start_ts: int,
    drain: Drain,
    before_ts: int | None = None,
    token_sid: str | None = None,
) -> tuple[list[PassbookEntry], WindowAttribution]:
    """Read the seed's passbook and replay its window. The passbook comes
    back too, covered as it was replayed, since verify_window reconciles
    the deposits against it."""
    entries = cover_shortfalls(
        fetch_passbook(conn, chain, seed_address, token_sid, before_ts)
    )
    replay_start = find_replay_start(seed_address, entries, window_start_ts)
    return entries, attribute_window(entries, replay_start, window_start_ts, drain)


def trace(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    seed_address: str,
    window: WindowAttribution,
    window_start_ts: int,
    drain: Drain,
    labels: Labels,
    before_ts: int | None = None,
    token_sid: str | None = None,
    limits: Limits = Limits(),
) -> list[Edge]:
    """Follow one replayed window both ways, upstream to where the money
    came from and downstream to where it went, and return the edges of
    both sides as one list."""
    deposits = inbound.seed_deposits(window, seed_address, window_start_ts)
    spends = outbound.seed_spends(window, seed_address)
    return (
        inbound.expand(conn, chain, deposits, drain, labels, limits, token_sid)
        + outbound.expand(conn, chain, spends, drain, labels, limits,
                          before_ts, token_sid)
    )


def build_edges(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    seed_address: str,
    window_start_ts: int,
    drain: Drain,
    labels: Labels,
    before_ts: int | None = None,
    token_sid: str | None = None,
    limits: Limits = Limits(),
) -> list[Edge]:
    """One whole query: replay the seed's window, then trace both ways.
    before_ts is the window end (exclusive), None meaning the end of the
    data. Asking for neither side is answered without reading anything."""
    if limits.max_in_hops <= 0 and limits.max_out_hops <= 0:
        return []
    _, window = replay_seed_window(
        conn, chain, seed_address, window_start_ts, drain, before_ts, token_sid
    )
    return trace(conn, chain, seed_address, window, window_start_ts, drain,
                 labels, before_ts, token_sid, limits)


def print_edges(edges: list[Edge]) -> None:
    """Group the edge list by explained event, each read from its furthest
    source through the seed to where the money went."""
    print(f"Edges: {len(edges)}")
    seen_events: list[str] = []
    for edge in edges:
        if edge.event_id not in seen_events:
            seen_events.append(edge.event_id)

    for event_id in seen_events:
        own = [edge for edge in edges if edge.event_id == event_id]
        print(f"\nevent {event_id} ({len(own)} edges)")
        for edge in sorted(own, key=lambda e: -e.hop):
            stop = f"  [{edge.stop}]" if edge.stop else ""
            print(f"  hop {edge.hop}  {edge.src} -> {edge.dst}  "
                  f"{edge.amount} ({float(edge.amount):.4f})  "
                  f"via {edge.via_tx} ({utc_time(edge.block_timestamp)}){stop}")


def main() -> None:
    """Usage:
      python -m backend.engine.query ADDR --chain bitcoin \\
          --window-start 2009-01-10 --window-end 2009-01-20 --max-in-hops 2
    """
    parser = argparse.ArgumentParser(
        description="Trace a seed address's in-window money and print the edge list"
    )
    parser.add_argument("address", help="seed address_sid as stored in the ledger")
    parser.add_argument("--chain", required=True, help="chain id, e.g. bitcoin")
    parser.add_argument("--method", required=True, choices=methods.all_ids(),
                        help="which deposits a spend draws on")
    parser.add_argument("--window-start", type=date.fromisoformat, required=True,
                        help="window start date (UTC, inclusive)")
    parser.add_argument("--window-end", type=date.fromisoformat, default=None,
                        help="window end date (UTC, inclusive); defaults to the end of the data")
    parser.add_argument("--max-in-hops", type=int, default=Limits.max_in_hops,
                        help="how far upstream to go, 0 for no inbound side"
                             " (default %(default)s)")
    parser.add_argument("--max-out-hops", type=int, default=Limits.max_out_hops,
                        help="how far downstream to go, 0 for no outbound side"
                             " (default %(default)s)")
    parser.add_argument("--min-amount", type=Fraction, default=Limits.min_amount,
                        help="drop edges below this amount (default %(default)s, no pruning)")
    parser.add_argument("--max-passbook-rows", type=int, default=Limits.max_passbook_rows,
                        help="treat a longer passbook as a high-traffic address"
                             " (default %(default)s)")
    parser.add_argument("--token", default=None, help="token_sid filter (multi-token chains)")
    parser.add_argument("--json", default=None, metavar="PATH",
                        help="also write the Sankey graph (nodes and links) to this file")
    args = parser.parse_args()
    drain = methods.get(args.method)

    window_start_ts, before_ts = window_bounds(args.window_start, args.window_end)
    limits = Limits(args.max_in_hops, args.max_out_hops,
                    args.min_amount, args.max_passbook_rows)
    chain = chains.get(args.chain)
    labels = Labels(chain)

    with db.connect(read_only=True) as conn:
        # The replay is done here rather than through build_edges: the
        # reconciliation below needs the passbook it read.
        entries, window = replay_seed_window(
            conn, chain, args.address, window_start_ts, drain, before_ts, args.token
        )
        edges = trace(conn, chain, args.address, window, window_start_ts, drain,
                      labels, before_ts, args.token, limits)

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
        from backend.sankey.assemble import assemble, to_dict

        graph = assemble(edges, labels)
        path = Path(args.json)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(to_dict(graph), indent=2))
        print(f"\nWrote {path}: {len(graph.nodes)} nodes, {len(graph.links)} links")


if __name__ == "__main__":
    main()
