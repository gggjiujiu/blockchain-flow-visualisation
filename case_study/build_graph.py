"""Runs one case study's query and keeps the result.

Every run gets a folder of its own, named for the time it started, holding
the query it was given (case.json) and the graph that came out (graph.json).
Runs therefore never overwrite each other, and the recorded query is what
actually ran rather than what someone meant to run.

  python -m case_study.build_graph ADDRESS --chain bitcoin --method fifo \\
      --window-start 2011-06-13 --window-end 2011-06-15 \\
      --max-in-hops 2 --max-out-hops 2
"""

import argparse
import json
import logging
import time
from datetime import date, datetime, timezone
from fractions import Fraction
from pathlib import Path

from backend import chains, db
from backend.chains import ChainInfo
from backend.engine import methods
from backend.engine.edges import Limits, verify_conservation
from backend.engine.query import replay_seed_window, trace
from backend.engine.queue_replay import verify_window
from backend.labels.services import Labels
from backend.logsetup import setup_logging
from backend.sankey.assemble import assemble, to_dict
from backend.timeutil import window_bounds

logger = logging.getLogger(__name__)

CASE_STUDY_DIR = Path(__file__).resolve().parent

CASE_FILE = "case.json"
GRAPH_FILE = "graph.json"
LOG_NAME = "build_graph"

_FOLDER_TIME_FORMAT = "%Y%m%d_%H%M%S"


def run_folder(chain: ChainInfo, now: datetime | None = None) -> Path:
    """A new folder for this run, under the chain it belongs to."""
    started = now or datetime.now()
    return CASE_STUDY_DIR / chain.id / started.strftime(_FOLDER_TIME_FORMAT)


def case_record(chain: ChainInfo, args: argparse.Namespace) -> dict:
    """The query, both as typed and as the engine received it.

    Addresses are given plainly on the command line and carry a chain
    prefix in the data, so both spellings are kept: the first is what a
    reader recognises, the second is what can be looked up.
    """
    token_sid = chain.token_sid(args.token) if args.token else None
    return {
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "chain": chain.id,
        "address": args.address,
        "address_sid": chain.address_sid(args.address),
        "token": args.token,
        "token_sid": token_sid,
        "method": args.method,
        "window_start": args.window_start.isoformat(),
        "window_end": args.window_end.isoformat() if args.window_end else None,
        "max_in_hops": args.max_in_hops,
        "max_out_hops": args.max_out_hops,
        # A Fraction has no JSON form of its own, and the exact value matters.
        "min_amount": str(args.min_amount),
        "max_passbook_rows": args.max_passbook_rows,
    }


def run(args: argparse.Namespace, folder: Path) -> Path:
    """Run the query and fill the folder. Returns where it went.

    The folder is made by the caller, which is what lets a caller running
    several of these steps put all their logs in one place.
    """
    chain = chains.get(args.chain)
    case = case_record(chain, args)
    (folder / CASE_FILE).write_text(json.dumps(case, indent=2) + "\n")
    logger.info("=== case %s %s ===", chain.id, folder.name)
    logger.info("seed %s, window %s ~ %s, method %s, hops %d in / %d out",
                case["address_sid"], case["window_start"],
                case["window_end"] or "end of data", case["method"],
                case["max_in_hops"], case["max_out_hops"])

    drain = methods.get(args.method)
    window_start_ts, before_ts = window_bounds(args.window_start, args.window_end)
    limits = Limits(args.max_in_hops, args.max_out_hops,
                    args.min_amount, args.max_passbook_rows)
    seed = case["address_sid"]
    token_sid = case["token_sid"]
    labels = Labels(chain)

    started = time.monotonic()
    with db.connect(read_only=True) as conn:
        # Replayed here rather than through build_edges because the
        # reconciliation below needs the passbook it read.
        replay_started = time.monotonic()
        entries, window = replay_seed_window(
            conn, chain, seed, window_start_ts, drain, before_ts, token_sid
        )
        logger.info("replayed the seed's window in %.1fs: %d passbook rows",
                    time.monotonic() - replay_started, len(entries))

        trace_started = time.monotonic()
        edges = trace(conn, chain, seed, window, window_start_ts, drain,
                      labels, before_ts, token_sid, limits)
        logger.info("traced both sides in %.1fs: %d edges",
                    time.monotonic() - trace_started, len(edges))

    assemble_started = time.monotonic()
    graph = assemble(edges, labels)
    (folder / GRAPH_FILE).write_text(json.dumps(to_dict(graph), indent=2))
    logger.info("assembled and wrote %s in %.1fs: %d nodes, %d links",
                GRAPH_FILE, time.monotonic() - assemble_started,
                len(graph.nodes), len(graph.links))

    _report_checks(entries, window_start_ts, window, edges)
    logger.info("=== done in %.1fs, results in %s ===",
                time.monotonic() - started, folder)
    return folder


def _report_checks(entries, window_start_ts, window, edges) -> None:
    """Report the engine's two self-checks. They are not written to the
    folder: a run that fails them should be looked at, not filed."""
    unaccounted = verify_window(entries, window_start_ts, window)
    logger.info("in-window deposits accounted for: %s",
                "yes" if not unaccounted else f"{len(unaccounted)} do not add up")
    for message in unaccounted:
        logger.warning("  %s", message)

    mismatches = verify_conservation(edges)
    logger.info("conservation: %s",
                "ok" if not mismatches else f"{len(mismatches)} mismatches")
    for message in mismatches:
        logger.warning("  %s", message)


def add_query_arguments(parser: argparse.ArgumentParser) -> None:
    """The arguments that define a case study's query.

    Shared so that a caller running this step as part of a longer sequence
    takes the same arguments, spelled the same way.
    """
    parser.add_argument("address", help="seed address, without the chain prefix")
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
    parser.add_argument("--token", default=None,
                        help="token contract address, without the chain prefix"
                             " (multi-token chains)")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run one case study's query and keep the result in a folder of its own"
    )
    add_query_arguments(parser)
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="show every step on the console; the log file keeps it either way")
    args = parser.parse_args()

    if args.window_end is not None and args.window_end < args.window_start:
        parser.error(f"window end {args.window_end} is before start {args.window_start}")

    folder = run_folder(chains.get(args.chain))
    folder.mkdir(parents=True, exist_ok=True)
    setup_logging(LOG_NAME, args.verbose, directory=folder)
    run(args, folder)


if __name__ == "__main__":
    main()
