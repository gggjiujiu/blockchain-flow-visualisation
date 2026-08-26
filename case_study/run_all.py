"""Runs a case study end to end: the query, then its labels.

Takes the same arguments as build_graph and carries its run folder through
the three steps that follow, so one command leaves a folder holding the
query, the graph, the addresses it mentions, and one log of the lot.

Each step can also be run on its own against an existing folder, which is
the better way to redo a later step without paying for the query again.

  python -m case_study.run_all ADDRESS --chain bitcoin --method fifo \\
      --window-start 2011-06-13 --window-end 2011-06-15
"""

import argparse
import logging
import time
from pathlib import Path

from backend import chains
from backend.logsetup import setup_logging
from case_study import build_graph, extract_addresses, fetch_tags, restore_addresses

logger = logging.getLogger(__name__)

LOG_NAME = "run_all"


def run_all(args: argparse.Namespace, folder: Path) -> Path:
    """Every step, in order. Returns the folder they filled.

    A step that fails stops the run, since each one works on what the last
    one wrote. The log says which step that was, and it can be run again on
    its own once whatever it complained about is dealt with.
    """
    started = time.monotonic()
    build_graph.run(args, folder)
    extract_addresses.extract(folder)
    restore_addresses.restore_all(folder)
    fetch_tags.fetch(folder)
    logger.info("=== all steps done in %.1fs: %s ===",
                time.monotonic() - started, folder)
    return folder


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run a case study's query and fetch its labels, in one go",
        epilog="The steps can also be run one at a time; see build_graph, "
               "extract_addresses, restore_addresses and fetch_tags.",
    )
    build_graph.add_query_arguments(parser)
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="show every step on the console; the log file keeps it either way")
    args = parser.parse_args()

    if args.window_end is not None and args.window_end < args.window_start:
        parser.error(f"window end {args.window_end} is before start {args.window_start}")

    folder = build_graph.run_folder(chains.get(args.chain))
    folder.mkdir(parents=True, exist_ok=True)
    setup_logging(LOG_NAME, args.verbose, directory=folder)
    run_all(args, folder)


if __name__ == "__main__":
    main()
