"""Collects the addresses a case study's graph mentions.

Reads graph.json from a run folder and writes addresses.txt beside it: one
address per line, sorted, in the lower case the ledger stores. That file is
the roster of what the case touched, and what the label steps work through.

  python -m case_study.extract_addresses case_study/bitcoin/20260825_224810
"""

import argparse
import json
import logging
import time
from pathlib import Path

from backend.engine.edges import BURN, MINT, UNRECORDED
from backend.logsetup import setup_logging

logger = logging.getLogger(__name__)

ADDRESSES_FILE = "addresses.txt"
LOG_NAME = "extract_addresses"

GRAPH_FILE = "graph.json"

# Nodes standing for something other than an address: money minted, money
# burned, and money the data never records arriving. No service has labels
# for these, and there is nothing to look up.
_NOT_ADDRESSES = frozenset({MINT, BURN, UNRECORDED})

_PREFIX_SEPARATOR = "_"


def strip_prefix(address_sid: str) -> str:
    """The address without the chain prefix the ledger puts in front.

    Splits at the first separator, so which chain it came from does not
    matter. An address of any chain has none of its own.
    """
    _, _, address = address_sid.partition(_PREFIX_SEPARATOR)
    return address


def addresses_in(graph: dict) -> list[str]:
    """The graph's real addresses, sorted and without repeats.

    One address at two hops is two nodes but one address, and its labels
    are the same either way. Sorted so that extracting the same graph
    twice gives the same file.
    """
    found = set()
    for node in graph["nodes"]:
        if node["kind"] in _NOT_ADDRESSES:
            continue
        found.add(strip_prefix(node["address"]))
    return sorted(found)


def extract(folder: Path) -> Path:
    """Write the run folder's addresses.txt. Returns where it went."""
    logger.info("=== extract addresses from %s ===", folder)

    started = time.monotonic()
    graph = json.loads((folder / GRAPH_FILE).read_text())
    addresses = addresses_in(graph)
    skipped = len(graph["nodes"]) - len(addresses)

    path = folder / ADDRESSES_FILE
    path.write_text("".join(f"{address}\n" for address in addresses))
    logger.info("wrote %s in %.1fs: %d addresses from %d nodes (%d not addresses "
                "or the same address at another hop)",
                ADDRESSES_FILE, time.monotonic() - started,
                len(addresses), len(graph["nodes"]), skipped)
    return path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Write a run folder's addresses.txt from its graph.json"
    )
    parser.add_argument("folder", type=Path, help="a run folder made by run_case")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="show every step on the console; the log file keeps it either way")
    args = parser.parse_args()

    if not (args.folder / GRAPH_FILE).exists():
        parser.error(f"no {GRAPH_FILE} in {args.folder}")

    setup_logging(LOG_NAME, args.verbose, directory=args.folder)
    extract(args.folder)


if __name__ == "__main__":
    main()
