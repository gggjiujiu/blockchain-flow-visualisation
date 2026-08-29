"""Copy a ledger unchanged and put an index on address_sid.

This is the obvious answer to a slow lookup, so the benchmark should be
able to say what it is worth here rather than only asserting it was
tried. The copy keeps the source's row order, so the only difference
from the unsorted baseline is the index.

    .venv/bin/python -m benchmark.build_indexed \\
        --source <baseline copy>/blockchain.duckdb \\
        --target <new copy>/blockchain.duckdb

The file is copied rather than rewritten through SQL because rewriting
would re-sort nothing but would still change how the rows sit on disk,
and the point is to hold that constant.
"""

import argparse
import shutil
import time
from pathlib import Path

import duckdb

from backend import chains
from benchmark.common import log_to, make_read_only, scalar

TABLE = chains.get("bitcoin").ledger_table


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Copy a ledger and index address_sid, keeping the row order"
    )
    parser.add_argument("--source", type=Path, required=True,
                        help="database file to copy")
    parser.add_argument("--target", type=Path, required=True,
                        help="database file to create")
    args = parser.parse_args()

    if not args.source.exists():
        parser.error(f"source does not exist: {args.source}")
    if args.target.exists():
        parser.error(f"target already exists, remove it first: {args.target}")

    args.target.parent.mkdir(parents=True, exist_ok=True)
    log_to(args.target.parent / "logs", "build_indexed")
    print(f"source : {args.source}")
    print(f"target : {args.target}", flush=True)

    started = time.perf_counter()
    shutil.copyfile(args.source, args.target)
    copy_s = time.perf_counter() - started
    print(f"copy took {copy_s:.0f}s = {copy_s / 60:.1f} min", flush=True)

    conn = duckdb.connect(str(args.target))
    before = args.target.stat().st_size

    # Timed through the close, since that is where DuckDB writes what the
    # index build left outstanding.
    started = time.perf_counter()
    conn.execute(f"CREATE INDEX ledger_address ON {TABLE} (address_sid)")
    rows = scalar(conn, f"SELECT count(*) FROM {TABLE}")
    conn.close()
    index_s = time.perf_counter() - started

    after = args.target.stat().st_size
    make_read_only(args.target)

    print(f"\nrows: {rows:,}")
    print(f"index build took {index_s:.0f}s = {index_s / 60:.1f} min")
    print(f"file size: {before / 1e9:.1f} GB -> {after / 1e9:.1f} GB "
          f"(index added {(after - before) / 1e9:.1f} GB)")


if __name__ == "__main__":
    main()
