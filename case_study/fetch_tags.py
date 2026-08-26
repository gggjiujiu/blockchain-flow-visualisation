"""Fetches GraphSense's tags for a run's addresses.

Reads addresses.txt from a run folder, works out what to ask about each
address, and fills in the chain's tags.jsonl cache. Addresses an earlier
run already asked about are left alone, so this can be run again as often
as wanted and only ever asks about what is new.

Bitcoin needs restore_addresses to have run first, since its lookups use
the restored capitalisation.

  python -m case_study.fetch_tags case_study/bitcoin/20260825_224810
"""

import argparse
import json
import logging
import time
from pathlib import Path

from backend import chains
from backend.chains import ChainInfo
from backend.labels import cache, firstbits, graphsense
from backend.logsetup import setup_logging

logger = logging.getLogger(__name__)

LOG_NAME = "fetch_tags"

ADDRESSES_FILE = "addresses.txt"
CASE_FILE = "case.json"


def read_addresses(folder: Path) -> list[str]:
    text = (folder / ADDRESSES_FILE).read_text()
    return [line for line in text.splitlines() if line]


def read_chain(folder: Path) -> ChainInfo:
    case = json.loads((folder / CASE_FILE).read_text())
    return chains.get(case["chain"])


def restored_forms(
    addresses: list[str], restored: dict[str, dict]
) -> tuple[dict[str, str], dict[str, int]]:
    """What to ask the service about each address, and a tally of the rest.

    For a chain whose addresses are case sensitive, where the ledger's own
    spelling finds nothing and the restored one has to be used instead.

    Returns the addresses worth asking about, each mapped to the spelling
    to ask with, keyed by the spelling the ledger uses. Anything left out
    is counted under why: an address with no capitalisation on record
    cannot be looked up, one that is not an address has nothing to look
    up, and one whose restoration has not been run yet is a missing step
    rather than an answer.
    """
    forms: dict[str, str] = {}
    skipped = {"not an address": 0, "no capitalisation on record": 0,
               "not restored yet": 0}

    for address in addresses:
        kind = firstbits.classify(address)
        if kind == firstbits.SOURCE_NONSTANDARD:
            skipped["not an address"] += 1
        elif kind == firstbits.SOURCE_BECH32:
            forms[address] = address
        elif address not in restored:
            skipped["not restored yet"] += 1
        elif restored[address]["restored"] is None:
            skipped["no capitalisation on record"] += 1
        else:
            forms[address] = restored[address]["restored"]

    return forms, skipped


def fetch(folder: Path) -> Path:
    """Fill in the chain's tags.jsonl for this run. Returns the cache."""
    chain = read_chain(folder)
    path = cache.tags_path(chain)
    logger.info("=== fetch tags for %s ===", folder)

    addresses = read_addresses(folder)
    if chain.case_sensitive_addresses:
        restored = cache.load(cache.restored_path(chain))
        forms, skipped = restored_forms(addresses, restored)
    else:
        # The ledger's spelling is the one the service knows, so every
        # address is asked about as it stands and none are left out.
        forms, skipped = {a: a for a in addresses}, {}

    logger.info("%d addresses: %d can be looked up", len(addresses), len(forms))
    reasons = ", ".join(f"{n} {reason}" for reason, n in skipped.items() if n)
    if reasons:
        logger.info("skipped %s", reasons)
    not_restored = skipped.get("not restored yet", 0)
    if not_restored:
        logger.warning("run restore_addresses first to cover the %d not restored yet",
                       not_restored)

    known = cache.load(path)
    todo = {a: form for a, form in forms.items() if a not in known}
    logger.info("of those %d: %d already in the cache, %d to ask about",
                len(forms), len(forms) - len(todo), len(todo))
    if not todo:
        return path

    started = time.monotonic()
    summaries = graphsense.fetch_tag_summaries(chain, sorted(todo.values()))
    logger.info("asked graphsense about %d addresses in %.1fs, %d answers back",
                len(todo), time.monotonic() - started, len(summaries))

    write_started = time.monotonic()
    # Answers come back under the spelling they were asked with, so each
    # address is looked up by the form it was asked about and stored under
    # the one the ledger and the cache are keyed by.
    answers = graphsense.by_request_address(summaries)
    written = tagged = 0
    for address, form in todo.items():
        summary = answers.get(form)
        if summary is None:
            logger.warning("no answer about %s", address)
            continue
        cache.append(path, cache.tags_record(address, summary))
        written += 1
        tagged += bool(summary.get("tag_count"))

    logger.info("%d answers written, %d of them with tags", written, tagged)
    logger.info("writing to %s took %.1fs", path.name, time.monotonic() - write_started)
    return path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fill in a chain's tags.jsonl from a run folder's addresses.txt"
    )
    parser.add_argument("folder", type=Path, help="a run folder made by build_graph")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="show every step on the console; the log file keeps it either way")
    args = parser.parse_args()

    for needed in (ADDRESSES_FILE, CASE_FILE):
        if not (args.folder / needed).exists():
            parser.error(f"no {needed} in {args.folder}")

    setup_logging(LOG_NAME, args.verbose, directory=args.folder)
    fetch(args.folder)


if __name__ == "__main__":
    main()
