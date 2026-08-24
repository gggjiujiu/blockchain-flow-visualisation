"""Sort a chain's passbook table by address, so reading one address can
skip most of the table instead of scanning it.

New rows always land at the end, so every load after a sort leaves an
unsorted tail and this has to be run again. A sorted copy is built beside
the live table and the two are swapped in one transaction, so a run that
dies partway leaves the ledger as it was.
"""

import argparse
import logging
import time
from datetime import date, datetime, timezone

import duckdb

from backend import chains, db
from backend.chains import ChainInfo
from backend.logsetup import setup_logging

logger = logging.getLogger(__name__)

# address_sid first is what lets a per-address read skip most of the table.
# The last three are the passbook's own order, so rows come off disk in the
# order the engine reads them.
SORT_KEY = "address_sid, token_sid, block_number, tx_index, pair_index"


def sorted_table(chain: ChainInfo) -> str:
    """Where the sorted copy is built before it takes over."""
    return f"{chain.ledger_table}_sorted"


def leftover_rows(conn: duckdb.DuckDBPyConnection, chain: ChainInfo) -> int | None:
    """Rows in a sorted copy left behind by an earlier run, or None when
    there is no such table."""
    present = conn.execute("""
        SELECT count(*) FROM information_schema.tables
        WHERE table_schema = ? AND table_name = 'ledger_sorted'
    """, [chain.id]).fetchall()[0][0]
    if not present:
        return None
    return conn.execute(f"SELECT count(*) FROM {sorted_table(chain)}").fetchall()[0][0]


def last_reorder(
    conn: duckdb.DuckDBPyConnection, chain: ChainInfo
) -> tuple[datetime, int, date | None] | None:
    """When this chain was last sorted, how many rows it held then, and the
    newest day it covered. None when it has never been sorted."""
    rows = conn.execute("""
        SELECT reordered_at, row_count, covered_through
        FROM ledger_reorders
        WHERE ledger_sid = ?
        ORDER BY reordered_at DESC
        LIMIT 1
    """, [chain.ledger_sid]).fetchall()
    return rows[0] if rows else None


def unsorted_tail(
    conn: duckdb.DuckDBPyConnection, chain: ChainInfo, since: datetime | None
) -> tuple[int, int, date | None, date | None]:
    """The days loaded since that moment: how many days, how many rows, and
    the first and last day they cover. since None counts every day, which is
    what a table that has never been sorted needs.

    Days are picked by when they were loaded, not by their own date, so a
    day backfilled or reloaded after a sort counts too even though its date
    is an older one.
    """
    return conn.execute("""
        SELECT count(*), coalesce(sum(row_count), 0),
               min(partition_date), max(partition_date)
        FROM loaded_partitions
        WHERE ledger_sid = ? AND table_name = 'ledger'
          AND (? IS NULL OR loaded_at > ?)
    """, [chain.ledger_sid, since, since]).fetchall()[0]


def format_duration(seconds: float) -> str:
    """Seconds as hours, minutes and seconds, dropping the parts that are
    zero, e.g. 2h 8m 14s or 47s."""
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes}m {secs}s"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def reorder(conn: duckdb.DuckDBPyConnection, chain: ChainInfo) -> bool:
    """Sort the chain's ledger table by address, in place.

    Returns False when it refused to run or stopped short, in which case
    the ledger has not been touched. Having nothing to do is not a failure
    and returns True.
    """
    run_started = time.monotonic()
    begun = datetime.now()
    # UTC without a timezone, the same way loaded_partitions stores
    # loaded_at, so the two can be compared.
    reordered_at = datetime.now(timezone.utc).replace(tzinfo=None)

    logger.info("=== ledger reorder %s ===", chain.ledger_sid)
    logger.info("Sort key: %s", SORT_KEY)

    leftover = leftover_rows(conn, chain)
    if leftover is not None:
        logger.error("%s already exists with %s rows, left by a run whose row "
                     "count did not match. Look at it, then drop it by hand "
                     "before reordering again.",
                     sorted_table(chain), f"{leftover:,}")
        return False

    last = last_reorder(conn, chain)
    if last is None:
        logger.info("Last reorder: none on record, treating the whole table "
                    "as unsorted")
        since = None
    else:
        since, previous_rows, previous_through = last
        logger.info("Last reorder: %s, covering through %s, %s rows",
                    since.strftime("%Y-%m-%d %H:%M"), previous_through,
                    f"{previous_rows:,}")

    live_table = chain.ledger_table
    total_rows = conn.execute(f"SELECT count(*) FROM {live_table}").fetchall()[0][0]
    logger.info("Now: %s rows", f"{total_rows:,}")

    days, tail_rows, first_day, last_day = unsorted_tail(conn, chain, since)
    if not days:
        logger.info("Nothing to do: no days loaded since the last reorder")
        return True
    logger.info("Unsorted tail: %s rows across %d day(s), %s ~ %s",
                f"{tail_rows:,}", days, first_day, last_day)

    copy = sorted_table(chain)
    sort_started = time.monotonic()
    conn.execute(f"""
        CREATE TABLE {copy} AS
        SELECT * FROM {live_table}
        ORDER BY {SORT_KEY}
    """)
    sort_seconds = time.monotonic() - sort_started
    logger.info("Sorted copy built in %s", format_duration(sort_seconds))

    sorted_rows = conn.execute(f"SELECT count(*) FROM {copy}").fetchall()[0][0]
    if sorted_rows != total_rows:
        logger.error("Row count mismatch: old table %s, new table %s",
                     f"{total_rows:,}", f"{sorted_rows:,}")
        logger.error("Old table left as it was. New table %s kept for "
                     "inspection.", copy)
        return False

    covered_through = conn.execute(
        f"SELECT max(partition_date) FROM {copy}").fetchall()[0][0]

    try:
        conn.execute("BEGIN TRANSACTION")
        conn.execute(f"DROP TABLE {live_table}")
        conn.execute(f"ALTER TABLE {copy} RENAME TO ledger")
        conn.execute("""
            INSERT INTO ledger_reorders (
                ledger_sid, reordered_at, row_count, covered_through,
                process_seconds
            ) VALUES (?, ?, ?, ?, ?)
        """, [chain.ledger_sid, reordered_at, sorted_rows, covered_through,
              sort_seconds])
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise

    logger.info("Done: %s rows, covering through %s",
                f"{sorted_rows:,}", covered_through)
    logger.info("Started %s, finished %s, took %s",
                begun.strftime("%Y-%m-%d %H:%M:%S"),
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                format_duration(time.monotonic() - run_started))
    return True


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Sort one chain's ledger table by address. Run it after "
                    "loading days, which leave an unsorted tail behind."
    )
    parser.add_argument("chain", help="chain id, e.g. bitcoin")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="show every message on the console; "
                             "the log file keeps it either way")
    args = parser.parse_args()

    setup_logging("reorder", args.verbose, args.chain)
    chain = chains.get(args.chain)

    with db.connect() as conn:
        if not reorder(conn, chain):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
