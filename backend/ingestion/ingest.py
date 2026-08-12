import argparse
import logging
from datetime import date, timedelta
from pathlib import Path

import duckdb

from backend import chains, db
from backend.ingestion.downloader import download_day, get_token, parse_filename
from backend.ingestion.loader import convert_day, register_existing_parquets
from backend.logsetup import setup_logging
from backend.partitions import RAW_TABLES

logger = logging.getLogger(__name__)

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
            logger.debug("Deleted: %s", path)


def ingest(chain_id: str, start_date: date, end_date: date) -> None:
    chain = chains.get(chain_id)
    logger.info("=== ingest %s %s ~ %s ===", chain_id, start_date, end_date)

    with db.connect() as conn:
        loaded = get_loaded_partitions(conn, chain.ledger_sid, start_date, end_date)
        token = get_token()

        skipped = 0
        current_date = start_date
        while current_date <= end_date:
            pending = get_pending_tables(current_date, loaded)

            # Heal record-less parquets (finished product on disk, no DB record)
            # before deciding what to download.
            if pending:
                registered = register_existing_parquets(conn, pending, chain, current_date)
                pending = [t for t in pending if t not in registered]

            if not pending:
                skipped += 1
                logger.debug("Skipping %s, all tables already loaded", current_date)
                current_date += timedelta(days=1)
                continue

            logger.debug("Processing %s / %s, pending tables: %s",
                         chain.ledger_sid, current_date, pending)

            downloads: list[tuple[Path, float | None]] = []
            converted: list[str] = []
            try:
                downloads = download_day(token, chain.id, current_date, pending)
                if downloads:
                    converted = convert_day(conn, downloads, chain, current_date)
            except Exception as e:
                logger.error("Failed to process %s: %s", current_date, e)

            # One line a day on the console, the detail of each file having
            # gone to the log file at DEBUG.
            if len(converted) == len(pending):
                logger.info("%s: %d table(s) done", current_date, len(converted))
            else:
                logger.warning("%s: %d of %d table(s) done",
                               current_date, len(converted), len(pending))

            # Only delete archives whose conversion succeeded; failed ones stay
            # in tmp so a rerun skips the download and goes straight to convert.
            done_paths = [
                p for p, _ in downloads
                if (parsed := parse_filename(p.name)) is not None
                and parsed.table in converted
            ]
            delete_files(done_paths)

            current_date += timedelta(days=1)

        print_summary(conn, chain.ledger_sid, start_date, end_date, skipped)


def print_summary(
    conn: duckdb.DuckDBPyConnection,
    ledger_sid: str,
    start_date: date,
    end_date: date,
    skipped: int = 0,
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

    # Only the failures are listed.
    failed: list[tuple[date, list[str]]] = []
    total = 0
    current_date = start_date
    while current_date <= end_date:
        total += 1
        loaded_tables = loaded_after.get(current_date, set())
        missing = [t for t in EXPECTED_TABLES if t not in loaded_tables]
        if missing:
            failed.append((current_date, missing))
        current_date += timedelta(days=1)

    logger.info("=== %s %s ~ %s: %d day(s), %d loaded now, "
                "%d already loaded, %d failed ===",
                ledger_sid, start_date, end_date,
                total, total - len(failed) - skipped, skipped, len(failed))
    for failed_date, missing in failed:
        logger.error("FAILED %s: missing %s", failed_date, missing)
    if failed:
        logger.info("Re-run ingest to retry the failed days.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Download and convert one chain's raw days, "
                    "healing already-converted parquets without re-downloading."
    )
    parser.add_argument("chain", help="chain id, e.g. bitcoin")
    parser.add_argument("start", type=date.fromisoformat, help="start date, e.g. 2009-01-03")
    parser.add_argument("end", type=date.fromisoformat, help="end date (inclusive)")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="show every file's progress on the console; "
                             "the log file keeps it either way")
    args = parser.parse_args()

    if args.end < args.start:
        parser.error(f"end {args.end} is before start {args.start}")

    setup_logging("ingest", args.verbose, args.chain)
    ingest(args.chain, args.start, args.end)


if __name__ == "__main__":
    main()