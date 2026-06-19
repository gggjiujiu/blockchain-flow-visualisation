from datetime import date, timedelta
from pathlib import Path

import duckdb

from downloader import download_day, get_token
from loader import TABLE_COLUMNS, load_day
from config import DB_PATH, TMP_DIR


LEDGER_SID_TO_CHAIN = {
    "bitcoin-mainnet": "bitcoin",
    "ethereum-mainnet": "ethereum",
}

TABLES = list(TABLE_COLUMNS.keys())


def get_loaded_partitions(
    ledger_sid: str, start_date: date, end_date: date
) -> dict[date, set[str]]:
    conn = duckdb.connect(str(DB_PATH))
    try:
        rows = conn.execute("""
            SELECT partition_date, table_name
            FROM loaded_partitions
            WHERE ledger_sid = ?
            AND partition_date BETWEEN ? AND ?
        """, [ledger_sid, start_date, end_date]).fetchall()
    finally:
        conn.close()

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
    return [t for t in TABLES if t not in already_loaded]


def delete_files(paths: list[Path], stop_at: Path) -> None:
    for path in paths:
        if path.exists():
            path.unlink()
            print(f"Deleted: {path}")
    if paths:
        current = paths[0].parent
        while current != stop_at:
            try:
                current.rmdir()
                print(f"Deleted empty dir: {current}")
                current = current.parent
            except OSError:
                break


def ingest(ledger_sid: str, start_date: date, end_date: date) -> None:
    chain = LEDGER_SID_TO_CHAIN.get(ledger_sid)
    if chain is None:
        print(f"Unknown ledger_sid: {ledger_sid}")
        return

    loaded = get_loaded_partitions(ledger_sid, start_date, end_date)
    token = get_token()

    current_date = start_date
    while current_date <= end_date:
        pending = get_pending_tables(current_date, loaded)

        if not pending:
            print(f"Skipping {current_date}, all tables already loaded")
            current_date += timedelta(days=1)
            continue

        print(f"\nProcessing {ledger_sid} / {current_date}")
        print(f"Pending tables: {pending}")

        try:
            paths = download_day(token, chain, current_date, pending)
            if paths:
                load_day(paths, ledger_sid, current_date)
        except Exception as e:
            print(f"Failed to process {current_date}: {e}")
        finally:
            delete_files(paths, stop_at=TMP_DIR)

        current_date += timedelta(days=1)

    print_summary(ledger_sid, start_date, end_date)


def print_summary(
    ledger_sid: str, start_date: date, end_date: date
) -> None:
    conn = duckdb.connect(str(DB_PATH))
    try:
        rows = conn.execute("""
            SELECT partition_date, table_name
            FROM loaded_partitions
            WHERE ledger_sid = ?
            AND partition_date BETWEEN ? AND ?
        """, [ledger_sid, start_date, end_date]).fetchall()
    finally:
        conn.close()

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
        missing = [t for t in TABLES if t not in loaded_tables]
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


if __name__ == "__main__":
    ingest(
        ledger_sid="bitcoin-mainnet",
        start_date=date(2026, 1, 1),
        end_date=date(2026, 1, 3),
    )