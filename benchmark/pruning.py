"""How much is it worth for a filter column to be the table's sort order?

The ledger is written one day at a time, so it is already ordered by
block_number while address_sid is scattered throughout. That means one
table holds both cases at once, and comparing two lookups against it
isolates the one variable that matters: whether a row group's recorded
min and max let the scan skip it unread.

The address lookup is the one the engine actually performs. The block
lookup stands in for what an address-sorted table would give it. Running
this before building a sorted copy is what makes the copy worth the wait.

    DATA_DIR=<directory holding the copy to measure> \\
        .venv/bin/python -m benchmark.pruning

Addresses come from a graph the query CLI wrote, so they are the real
counterparties of the benchmark case rather than an arbitrary sample.
Blocks are spread over the whole table, so no two lookups read the same
part of it. Both samples are fixed, so a rerun measures the same keys.
"""

import argparse
import json
import random
import statistics
import time
from pathlib import Path

import duckdb

from backend import chains
from backend.config import DATA_DIR, DB_PATH, LOG_DIR
from benchmark.common import log_to

TABLE = chains.get("bitcoin").ledger_table
COLUMNS = "block_number, tx_index, tx_sid, net_amount, block_timestamp, partition_date"
LOOKUPS = 30
# Fixed, so a rerun measures the same keys as the run being reported.
SAMPLE_SEED = 0


def counterparty_addresses(graph_path: Path, limit: int) -> list[str]:
    """A sample of the graph's addresses, minus the seed, which is not a
    counterparty.

    Sorted before sampling because a set of strings iterates in a different
    order every run, which would leave the seeded sample picking the same
    positions out of a different list.
    """
    graph = json.loads(graph_path.read_text())
    addresses = {node["address"] for node in graph["nodes"]
                 if node.get("kind") == "address" and node.get("hop") != 0}
    return random.Random(SAMPLE_SEED).sample(sorted(addresses), limit)


def spread_blocks(conn: duckdb.DuckDBPyConnection, limit: int) -> list[int]:
    """Block numbers spread evenly through the table, counted in rows.

    Every block sits in a narrow slice of a table written a day at a time,
    so blocks taken from one day would all land in the same row group and
    every lookup after the first would read it from memory. Spreading by
    date is not enough either: the early years are so sparse that two of
    them fit in one row group. Counting rows is what puts the lookups in
    different parts of the file.
    """
    days = conn.execute(f"""
        SELECT min(block_number), count(*) FROM {TABLE}
        GROUP BY partition_date
        ORDER BY partition_date
    """).fetchall()
    total = sum(rows for _, rows in days)

    blocks: list[int] = []
    targets = [total * i // limit for i in range(limit)]
    seen = 0
    for block, rows in days:
        while targets and targets[0] < seen + rows:
            blocks.append(block)
            targets.pop(0)
        seen += rows
    return blocks


def bench(conn: duckdb.DuckDBPyConnection, label: str, sql: str, keys: list) -> float:
    """Time one lookup per key and return the mean, in seconds.

    The first is dropped: it pays the one off cost of the connection
    reading the table's metadata, which every later lookup then reuses.
    """
    times, rows = [], 0
    for key in keys:
        started = time.perf_counter()
        rows += len(conn.execute(sql, [key]).fetchall())
        times.append(time.perf_counter() - started)
    times = times[1:]
    print(f"{label:<46} median {statistics.median(times) * 1000:8.1f} ms"
          f"   mean {statistics.mean(times) * 1000:8.1f} ms   ({rows} rows)")
    return statistics.mean(times)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compare a lookup that can skip row groups with one that cannot"
    )
    parser.add_argument("--graph", type=Path, default=DATA_DIR / "allinvain.json",
                        help="query CLI --json output to take addresses from"
                             " (default %(default)s)")
    args = parser.parse_args()

    log_to(LOG_DIR, "pruning")
    conn = duckdb.connect(str(DB_PATH), read_only=True)
    addresses = counterparty_addresses(args.graph, LOOKUPS)
    blocks = spread_blocks(conn, LOOKUPS)

    print(f"database: {DB_PATH}")
    print(f"cold process, {LOOKUPS} lookups each, first one dropped\n")

    scattered = bench(
        conn, "address_sid = ?   (not the sort order: no skipping)",
        f"SELECT {COLUMNS} FROM {TABLE} WHERE address_sid = ? LIMIT 100001",
        addresses)
    ordered = bench(
        conn, "block_number = ?  (is the sort order: skipping works)",
        f"SELECT {COLUMNS} FROM {TABLE} WHERE block_number = ? LIMIT 100001",
        blocks)

    print(f"\nbeing able to skip row groups is worth {scattered / ordered:.0f}x here")


if __name__ == "__main__":
    main()
