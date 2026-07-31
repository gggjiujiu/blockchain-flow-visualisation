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
from backend.engine.balance import find_replay_start, running_balance
from backend.engine.datasource import PassbookEntry, fetch_passbook
from backend.engine.edges import Edge, Limits, verify_conservation
from backend.engine.inbound import expand, seed_deposits
from backend.engine.queue_replay import WindowAttribution, attribute_window, verify_window
from backend.timeutil import utc_time, window_bounds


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
      python -m backend.engine.query ADDR --chain bitcoin \\
          --window-start 2009-01-10 --window-end 2009-01-20 --max-in-hops 2
    """
    parser = argparse.ArgumentParser(
        description="Trace a seed address's in-window money and print the edge list"
    )
    parser.add_argument("address", help="seed address_sid as stored in the ledger")
    parser.add_argument("--chain", required=True, help="chain id, e.g. bitcoin")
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

    window_start_ts, before_ts = window_bounds(args.window_start, args.window_end)
    limits = Limits(args.max_in_hops, args.max_out_hops,
                    args.min_amount, args.max_passbook_rows)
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
        from backend.sankey.assemble import assemble, to_dict

        graph = assemble(edges)
        path = Path(args.json)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(to_dict(graph), indent=2))
        print(f"\nWrote {path}: {len(graph.nodes)} nodes, {len(graph.links)} links")


if __name__ == "__main__":
    main()
