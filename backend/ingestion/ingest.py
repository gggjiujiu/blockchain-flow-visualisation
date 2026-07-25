import argparse
from datetime import date, timedelta
from pathlib import Path

import duckdb

from backend import chains, db
from backend.ingestion.downloader import download_day, get_token, parse_filename
from backend.ingestion.loader import convert_day, register_existing_parquets
from backend.partitions import RAW_TABLES


EXPECTED_TABLES = list(RAW_TABLES)


def get_loaded_partitions(
    conn: duckdb.DuckDBPyConnection,
    ledger_sid: str,
    start_date: date,
    end_date: date,
) -> dict[date, set[str]]:
    rows = conn.execute("""
        SELECT partition_date, table_name
        FROM loaded_partitions
        WHERE ledger_sid = ?
        AND partition_date BETWEEN ? AND ?
    """, [ledger_sid, start_date, end_date]).fetchall()

    result: dict[date, set[str]] = {}
    for partition_date, table_name in rows:
        if partition_date not in result:
            result[partition_date] = set()
        result[partition_date].add(table_name)
    return result


def get_pending_tables(
    target_date: date, loaded: dict[date, set[str]]
) -> list[str]:
    already_loaded = loaded.get(target_date, set())
    return [t for t in EXPECTED_TABLES if t not in already_loaded]


# Leftover empty date directories are deliberately not cleaned up: they cost
# nothing and removing them safely isn't worth the recursive-delete risk.
def delete_files(paths: list[Path]) -> None:
    for path in paths:
        if path.exists():
            path.unlink()
            print(f"Deleted: {path}")


def ingest(chain_id: str, start_date: date, end_date: date) -> None:
    chain = chains.get(chain_id)

    with db.connect() as conn:
        loaded = get_loaded_partitions(conn, chain.ledger_sid, start_date, end_date)
        token = get_token()

        current_date = start_date
        while current_date <= end_date:
            pending = get_pending_tables(current_date, loaded)

            # Heal record-less parquets (finished product on disk, no DB record)
            # before deciding what to download.
            if pending:
                registered = register_existing_parquets(conn, pending, chain, current_date)
                pending = [t for t in pending if t not in registered]

            if not pending:
                print(f"Skipping {current_date}, all tables already loaded")
                current_date += timedelta(days=1)
                continue

            print(f"\nProcessing {chain.ledger_sid} / {current_date}")
            print(f"Pending tables: {pending}")

            downloads: list[tuple[Path, float]] = []
            converted: list[str] = []
            try:
                downloads = download_day(token, chain.id, current_date, pending)
                if downloads:
                    converted = convert_day(conn, downloads, chain, current_date)
            except Exception as e:
                print(f"Failed to process {current_date}: {e}")

            # Only delete archives whose conversion succeeded; failed ones stay
            # in tmp so a rerun skips the download and goes straight to convert.
            done_paths = [
                p for p, _ in downloads
                if (parsed := parse_filename(p.name)) is not None
                and parsed.table in converted
            ]
            delete_files(done_paths)

            current_date += timedelta(days=1)

        print_summary(conn, chain.ledger_sid, start_date, end_date)


def print_summary(
    conn: duckdb.DuckDBPyConnection,
    ledger_sid: str,
    start_date: date,
    end_date: date,
) -> None:
    rows = conn.execute("""
        SELECT partition_date, table_name
        FROM loaded_partitions
        WHERE ledger_sid = ?
        AND partition_date BETWEEN ? AND ?
    """, [ledger_sid, start_date, end_date]).fetchall()

    loaded_after: dict[date, set[str]] = {}
    for partition_date, table_name in rows:
        if partition_date not in loaded_after:
            loaded_after[partition_date] = set()
        loaded_after[partition_date].add(table_name)

    print(f"\n=== Summary for {ledger_sid} ({start_date} to {end_date}) ===")
    current_date = start_date
    all_success = True
    while current_date <= end_date:
        loaded_tables = loaded_after.get(current_date, set())
        missing = [t for t in EXPECTED_TABLES if t not in loaded_tables]
        if missing:
            print(f"FAILED {current_date}: missing {missing}")
            all_success = False
        else:
            print(f"OK     {current_date}")
        current_date += timedelta(days=1)

    if all_success:
        print("\nAll tables loaded successfully!")
    else:
        print("\nSome tables failed. Re-run ingest to retry.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Download and convert one chain's raw days, "
                    "healing already-converted parquets without re-downloading."
    )
    parser.add_argument("chain", help="chain id, e.g. bitcoin")
    parser.add_argument("start", type=date.fromisoformat, help="start date, e.g. 2009-01-03")
    parser.add_argument("end", type=date.fromisoformat, help="end date (inclusive)")
    args = parser.parse_args()

    if args.end < args.start:
        parser.error(f"end {args.end} is before start {args.start}")

    ingest(args.chain, args.start, args.end)


if __name__ == "__main__":
    main()