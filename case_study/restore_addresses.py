"""Works out the original capitalisation of a run's Bitcoin addresses.

Reads addresses.txt from a run folder and fills in the chain's restored.jsonl
cache, asking WalletExplorer only about addresses no earlier run has settled.
Each answer is written as it arrives, so a run that stops partway keeps
everything it already had and a rerun carries on where it left off.

Ethereum needs none of this and the run does nothing.

  python -m case_study.restore_addresses case_study/bitcoin/20260825_224810
"""

import argparse
import json
import logging
import time
from collections import Counter
from pathlib import Path

from backend import chains
from backend.chains import ChainInfo
from backend.labels import cache, firstbits
from backend.logsetup import setup_logging

logger = logging.getLogger(__name__)

LOG_NAME = "restore_addresses"

ADDRESSES_FILE = "addresses.txt"
CASE_FILE = "case.json"


def read_addresses(folder: Path) -> list[str]:
    """The run's addresses, in the order the file lists them."""
    text = (folder / ADDRESSES_FILE).read_text()
    return [line for line in text.splitlines() if line]


def read_chain(folder: Path) -> ChainInfo:
    """Which chain this run was for, from the query it recorded."""
    case = json.loads((folder / CASE_FILE).read_text())
    return chains.get(case["chain"])


def restore_all(folder: Path) -> Path:
    """Fill in the chain's restored.jsonl for this run. Returns the cache."""
    chain = read_chain(folder)
    path = cache.restored_path(chain)
    logger.info("=== restore addresses for %s ===", folder)

    if not chain.case_sensitive_addresses:
        logger.info("%s addresses are not case sensitive, nothing to restore",
                    chain.id)
        return path

    addresses = read_addresses(folder)
    known = cache.load(path)

    # One pass over the roster: what it is made of, and what is left to ask
    # about. The make-up is counted over all of it rather than only this
    # run's work, so it reads the same however much an earlier run cached.
    # Only addresses that need the service are worth a line in the file;
    # the other two kinds are settled by looking at the address.
    kinds = Counter()
    todo = []
    for address in addresses:
        kind = firstbits.classify(address)
        kinds[kind] += 1
        if kind == firstbits.SOURCE_FIRSTBITS and address not in known:
            todo.append(address)

    needed = kinds[firstbits.SOURCE_FIRSTBITS]
    logger.info("%d addresses: %d need a lookup, %d bech32, %d not addresses",
                len(addresses), needed, kinds[firstbits.SOURCE_BECH32],
                kinds[firstbits.SOURCE_NONSTANDARD])
    logger.info("of those %d: %d already in the cache, %d to ask about",
                needed, needed - len(todo), len(todo))

    started = time.monotonic()
    done = found = 0
    write_seconds = 0.0
    for address in todo:
        try:
            restored = firstbits.restore(address)
        except firstbits.Unreachable as e:
            # Not an answer, so nothing is recorded: leaving the address out
            # is what makes a later run ask again rather than trust a gap.
            logger.error("stopping after %d of %d: %s", done, len(todo), e)
            break

        found += restored is not None
        write_started = time.monotonic()
        cache.append(path, cache.restored_record(address, restored))
        write_seconds += time.monotonic() - write_started
        done += 1

    logger.info("asked firstbits about %d of %d addresses in %.1fs",
                done, len(todo), time.monotonic() - started)
    logger.info("%d restored, %d had no record", found, done - found)
    logger.info("writing to %s took %.1fs", path.name, write_seconds)
    logger.info("=== %s ===", path)
    return path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fill in a chain's restored.jsonl from a run folder's addresses.txt"
    )
    parser.add_argument("folder", type=Path, help="a run folder made by build_graph")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="show every step on the console; the log file keeps it either way")
    args = parser.parse_args()

    for needed in (ADDRESSES_FILE, CASE_FILE):
        if not (args.folder / needed).exists():
            parser.error(f"no {needed} in {args.folder}")

    setup_logging(LOG_NAME, args.verbose, directory=args.folder)
    restore_all(args.folder)


if __name__ == "__main__":
    main()
