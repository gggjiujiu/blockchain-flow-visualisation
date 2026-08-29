"""Where does a query's time actually go?

Runs the Allinvain query and times each thing it asks storage for, so the
cost lands on a named component instead of a single wall-clock number.
The query is hard coded: this is one specific benchmark case, and being
able to reproduce its exact numbers matters more than being general.

Which database it reads is set by DATA_DIR, as everywhere else:

    DATA_DIR=<directory holding the copy to measure> \\
        .venv/bin/python -m benchmark.profile_trace

The timers are wrapped around the call sites at import time, so nothing
under backend/ is modified. Two of them (attribute_deposit and
attribute_spend) contain net_tx_rows, so their totals overlap with it on
purpose: that shows how much of the parent is the child.
"""

import collections
import functools
import time
from datetime import date

from backend import chains, db
from backend.config import DB_PATH, LOG_DIR
from backend.engine import (
    counterparties,
    datasource,
    inbound,
    methods,
    outbound,
    query,
)
from backend.engine.edges import Limits
from backend.labels.services import Labels
from backend.timeutil import window_bounds
from benchmark.common import log_to

SEED = "0_1kptdmb6p7h3ycwsyfqremkgmshqe1q3jg"
WINDOW_START = date(2011, 6, 13)
WINDOW_END = date(2011, 6, 15)
METHOD = "fifo"
MIN_AMOUNT = 100_000_000  # 1 BTC in satoshi
MAX_IN_HOPS = 2
MAX_OUT_HOPS = 2

TOTALS: dict[str, float] = collections.defaultdict(float)
COUNTS: dict[str, int] = collections.defaultdict(int)


def timed(label: str, func):
    """Return func wrapped so its time and call count are accumulated."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        started = time.perf_counter()
        try:
            return func(*args, **kwargs)
        finally:
            TOTALS[label] += time.perf_counter() - started
            COUNTS[label] += 1
    return wrapper


def install_timers() -> None:
    """Wrap every place the engine reaches for data.

    Each importing module gets its own patch because they imported the
    functions by name, so replacing the original alone would miss them.
    """
    counterparties.net_tx_rows = timed(
        "net_tx_rows (parquet day file)", counterparties.net_tx_rows)

    datasource.fetch_passbook = timed(
        "fetch_passbook (seed only)", datasource.fetch_passbook)
    query.fetch_passbook = datasource.fetch_passbook

    bounded = timed("fetch_bounded_passbook (ledger)",
                    datasource.fetch_bounded_passbook)
    datasource.fetch_bounded_passbook = bounded
    inbound.fetch_bounded_passbook = bounded
    outbound.fetch_bounded_passbook = bounded

    inbound.attribute_deposit = timed(
        "attribute_deposit (incl. net_tx_rows)", inbound.attribute_deposit)
    outbound.attribute_spend = timed(
        "attribute_spend (incl. net_tx_rows)", outbound.attribute_spend)

    # Each side is two halves: the first explains a counterparty's whole
    # spend or deposit and is cached, the second cuts this event's share
    # out of it.
    inbound.attribute_payer_spend = timed(
        "attribute_payer_spend (cpu)", inbound.attribute_payer_spend)
    inbound.scale_sources = timed("scale_sources (cpu)", inbound.scale_sources)
    outbound.attribute_recipient_deposit = timed(
        "attribute_recipient_deposit (cpu)", outbound.attribute_recipient_deposit)
    outbound.scale_trail = timed("scale_trail (cpu)", outbound.scale_trail)

    # Labels decide where tracing stops, and a miss can reach the network.
    Labels.prefetch = timed("labels.prefetch (may hit network)", Labels.prefetch)
    Labels.get = timed("labels.get", Labels.get)


def report(edges_count: int, wall: float, replay_s: float, trace_s: float) -> None:
    print(f"\n{'=' * 74}")
    print(f"Allinvain: {edges_count} edges, wall {wall:.1f}s")
    print(f"  replay_seed_window {replay_s:7.2f}s")
    print(f"  trace              {trace_s:7.2f}s\n")
    print(f"{'component':<40} {'calls':>7} {'total':>9} {'%trace':>8} {'avg ms':>9}")
    for label, total in sorted(TOTALS.items(), key=lambda item: -item[1]):
        calls = COUNTS[label]
        print(f"{label:<40} {calls:>7} {total:>8.2f}s "
              f"{100 * total / trace_s:>7.1f}% {1000 * total / calls:>8.1f}")

    leaves = (TOTALS["fetch_bounded_passbook (ledger)"]
              + TOTALS["net_tx_rows (parquet day file)"])
    print(f"\nI/O leaves (bounded passbook + parquet) = {leaves:.2f}s "
          f"= {100 * leaves / trace_s:.1f}% of trace")


def main() -> None:
    log_to(LOG_DIR, "profile_trace")
    install_timers()

    window_start_ts, before_ts = window_bounds(WINDOW_START, WINDOW_END)
    limits = Limits(MAX_IN_HOPS, MAX_OUT_HOPS, MIN_AMOUNT, Limits.max_passbook_rows)
    chain = chains.get("bitcoin")
    drain = methods.get(METHOD)
    labels = Labels(chain)

    print(f"database: {DB_PATH}", flush=True)

    wall = time.perf_counter()
    with db.connect(read_only=True) as conn:
        started = time.perf_counter()
        _, window = query.replay_seed_window(
            conn, chain, SEED, window_start_ts, drain, before_ts, None)
        replay_s = time.perf_counter() - started

        started = time.perf_counter()
        edges = query.trace(conn, chain, SEED, window, window_start_ts, drain,
                            labels, before_ts, None, limits)
        trace_s = time.perf_counter() - started
    wall = time.perf_counter() - wall

    report(len(edges), wall, replay_s, trace_s)


if __name__ == "__main__":
    main()
