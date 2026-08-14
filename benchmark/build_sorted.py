"""Write an address-sorted copy of a ledger into its own database file.

A DuckDB table cannot be reordered where it stands, so the copy is made
by reading the source in the wanted order and writing a new table. The
source is attached read only and is never touched.

    .venv/bin/python -m benchmark.build_sorted \\
        --source <baseline copy>/blockchain.duckdb \\
        --target <new copy>/blockchain.duckdb

The copy is named blockchain.duckdb inside a directory of its own so
DATA_DIR can point at it and the whole engine runs against it unchanged.
The raw day files a query also needs are linked, not copied.

How long this takes is itself a result: sorting has to be redone after
every load, so it is a running cost rather than a one off.
"""

import argparse
import time
from pathlib import Path

import duckdb

from benchmark.common import link_parquet, log_to, make_read_only, scalar

SORT_KEY = "address_sid, block_number, tx_index"
MEMORY_LIMIT = "60GB"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build an address-sorted copy of a ledger in a new database file"
    )
    parser.add_argument("--source", type=Path, required=True,
                        help="database file to read, opened read only")
    parser.add_argument("--target", type=Path, required=True,
                        help="database file to create")
    parser.add_argument("--sort-key", default=SORT_KEY,
                        help="ORDER BY clause (default %(default)s)")
    args = parser.parse_args()

    if not args.source.exists():
        parser.error(f"source does not exist: {args.source}")
    if args.target.exists():
        parser.error(f"target already exists, remove it first: {args.target}")

    args.target.parent.mkdir(parents=True, exist_ok=True)
    log_to(args.target.parent / "logs", "build_sorted")
    print(f"source   : {args.source}")
    print(f"target   : {args.target}")
    print(f"sort key : {args.sort_key}", flush=True)

    conn = duckdb.connect(str(args.target))
    conn.execute(f"SET memory_limit='{MEMORY_LIMIT}'")
    conn.execute(f"SET temp_directory='{args.target.parent / 'sort_tmp'}'")
    conn.execute(f"ATTACH '{args.source}' AS src (READ_ONLY)")

    started = time.perf_counter()
    conn.execute(f"""
        CREATE TABLE ledger AS
        SELECT * FROM src.main.ledger
        ORDER BY {args.sort_key}
    """)
    build_s = time.perf_counter() - started

    rows = scalar(conn, "SELECT count(*) FROM ledger")
    source_rows = scalar(conn, "SELECT count(*) FROM src.main.ledger")
    conn.close()

    link_parquet(args.source.parent, args.target.parent)
    make_read_only(args.target)

    print(f"\nrows: {rows:,} (source {source_rows:,}) "
          f"{'OK' if rows == source_rows else 'MISMATCH'}")
    print(f"sort + write took {build_s:.0f}s = {build_s / 60:.1f} min")
    print(f"file size: {args.target.stat().st_size / 1e9:.1f} GB")


if __name__ == "__main__":
    main()
