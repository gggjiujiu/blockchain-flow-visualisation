"""Load raw daily parquets into the shared passbook table (ledger).

- Per-day flow: join the three raw tables, net rows per (address, token,
  tx), insert sorted by address for fast per-address queries.
- The insert and its progress record commit in one transaction, so
  reruns never double-load a day.
- Amounts stay VARCHAR end to end; all arithmetic uses Python ints.
"""

import argparse
import logging
import time
from datetime import date, timedelta

import duckdb
import pyarrow as pa

from backend import chains, db
from backend.chains import ChainInfo
from backend.logsetup import setup_logging
from backend.partitions import RAW_TABLES, parquet_path, record_partition

logger = logging.getLogger(__name__)

_BATCH_ROWS = 1 << 20

_DAY_ROWS_SCHEMA = pa.schema([
    ("address_sid", pa.string()),
    ("token_sid", pa.string()),
    ("block_number", pa.int32()),
    ("tx_index", pa.int32()),
    ("tx_sid", pa.string()),
    ("net_amount", pa.string()),
    ("block_timestamp", pa.int64()),
])


def recorded_tables(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    start: date | None = None,
    end: date | None = None,
) -> dict[date, dict[str, int]]:
    """What each day already has on record, table name to row count,
    'ledger' included."""
    rows = conn.execute("""
        SELECT partition_date, list(table_name), list(row_count)
        FROM loaded_partitions
        WHERE ledger_sid = ?
          AND partition_date BETWEEN COALESCE(?, DATE '0001-01-01')
                                 AND COALESCE(?, DATE '9999-12-31')
        GROUP BY partition_date
    """, [chain.ledger_sid, start, end]).fetchall()
    return {
        partition_date: dict(zip(tables, counts))
        for partition_date, tables, counts in rows
    }


def missing_raw_tables(recorded_day: dict[str, int]) -> list[str]:
    """Which of the three raw tables that day has no record of."""
    return [table for table in RAW_TABLES if table not in recorded_day]


def pending_dates(recorded: dict[date, dict[str, int]]) -> list[date]:
    """Days whose three raw tables are all recorded but that have no
    'ledger' record yet, in date order."""
    return sorted(
        day for day, tables in recorded.items()
        if not missing_raw_tables(tables) and "ledger" not in tables
    )


def incomplete_dates(
    recorded: dict[date, dict[str, int]],
    start: date | None = None,
    end: date | None = None,
) -> dict[date, list[str]]:
    """Days whose three raw tables are not all recorded, and which ones are
    missing, in date order.

    With start and end given, every day in that range is checked, so a day
    with no record at all is reported too. Without them, only the days that
    already have some record can be checked.
    """
    if start is not None and end is not None:
        days = []
        day = start
        while day <= end:
            days.append(day)
            day += timedelta(days=1)
    else:
        days = sorted(recorded)

    incomplete = {}
    for day in days:
        missing = missing_raw_tables(recorded.get(day, {}))
        if missing:
            incomplete[day] = missing
    return incomplete


def load_pending(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    start: date | None = None,
    end: date | None = None,
) -> None:
    """Build the ledger for every day that is ready for it, in date order.

    Each day in the range falls into one of three kinds: short of raw tables,
    which is warned about; already built, which is skipped; or ready, which is
    loaded. start and end may be left out to cover every day on record.
    """
    logger.info("=== ledger build %s %s ~ %s ===",
                chain.ledger_sid, start or "beginning", end or "latest")

    recorded = recorded_tables(conn, chain, start, end)

    incomplete = incomplete_dates(recorded, start, end)
    for day, missing in incomplete.items():
        logger.warning("%s: raw tables incomplete, missing %s", day, missing)

    done = {
        day: tables["ledger"] for day, tables in sorted(recorded.items())
        if "ledger" in tables and day not in incomplete
    }
    for day, row_count in done.items():
        logger.debug("Already loaded (%d rows), skipping: %s / %s",
                     row_count, chain.ledger_sid, day)

    dates = pending_dates(recorded)
    if dates:
        logger.info("Pending %d day(s): %s ~ %s", len(dates), dates[0], dates[-1])
    else:
        logger.info("Nothing to do: no pending days")

    total = 0
    for target_date in dates:
        total += load_day(conn, chain, target_date)

    logger.info("Done: %d rows across %d day(s), %d incomplete, %d already loaded",
                total, len(dates), len(incomplete), len(done))


def net_day_rows(
    conn: duckdb.DuckDBPyConnection, chain: ChainInfo, target_date: date
) -> tuple[pa.Table, int]:
    """Read one day's raw rows, net them per (address, token, tx) in Python,
    and return them sorted by (address, token, block, tx order), with a count
    of the rows left out.

    A transfer is dropped when the day's files cannot say which block it is
    in, since there is nowhere to put it. Raising instead would lose every
    day after this one, which is worse. The count comes back so the
    partition can record how much it is missing."""
    paths = {t: parquet_path(chain, target_date, t) for t in RAW_TABLES}
    for path in paths.values():
        if not path.exists():
            raise FileNotFoundError(f"missing parquet, run ingest first: {path}")

    # SQL does joins and row ownership only — no amount arithmetic here.
    # The owner address should never be NULL: a mint row's owner is its
    # receiver, a burn row's owner is its spender, and outputs with no
    # address (e.g. OP_RETURN) never appear in the upstream files at all.
    # So a NULL owner means broken data — the loop below raises instead
    # of silently dropping the row.
    select_sql = f"""
        SELECT
            CASE WHEN tt.category IN ('withdrawal', 'burn')
                 THEN tt.spender_address_sid
                 ELSE tt.receiver_address_sid END AS address_sid,
            tt.token_sid,
            tt.tx_sid,
            tt.amount,
            tt.category IN ('withdrawal', 'burn') AS is_outflow,
            b.block_number,
            tx.tx_index,
            b."timestamp" AS block_timestamp
        FROM read_parquet('{paths["token_transfer"]}') tt
        LEFT JOIN read_parquet('{paths["transaction"]}') tx ON tt.tx_sid = tx.tx_sid
        LEFT JOIN read_parquet('{paths["block"]}') b ON tx.block_sid = b.block_sid
        ORDER BY address_sid, tt.token_sid, b.block_number, tx.tx_index
    """

    # (address, token, tx) -> [net, block_number, tx_index, block_timestamp]
    groups: dict[tuple[str, str, str], list] = {}
    skipped = 0
    reader = conn.execute(select_sql).to_arrow_reader(_BATCH_ROWS)
    for batch in reader:
        columns = [batch.column(i).to_pylist() for i in range(batch.num_columns)]
        for address, token, tx_sid, amount, is_outflow, block_number, tx_index, ts in zip(*columns):
            if address is None:
                raise RuntimeError(
                    f"{tx_sid}: owner address is NULL; unexpected upstream data"
                )
            if block_number is None or tx_index is None or ts is None:
                # Which join failed is worth recording: tx_index comes from
                # the transaction, the rest from the block.
                skipped += 1
                if tx_index is None:
                    logger.debug("%s: %s has no transaction row, skipping",
                                 target_date, tx_sid)
                else:
                    logger.debug("%s: %s is in a block the day's files do not "
                                 "have, skipping", target_date, tx_sid)
                continue
            value = -int(amount) if is_outflow else int(amount)
            key = (address, token, tx_sid)
            entry = groups.get(key)
            if entry is None:
                groups[key] = [value, block_number, tx_index, ts]
            else:
                entry[0] += value

    # Already in final insert order, no re-sort needed: the SQL ORDER BY
    # sorts rows by (address, token, block, tx order), rows of one group
    # all share the same sort key (one tx = one block position), and a
    # Python dict preserves first-insertion order.
    if skipped:
        logger.warning("%s: left out %d transfer row(s) that could not be "
                       "placed in a block", target_date, skipped)

    ordered = list(groups.items())
    return pa.table(
        [
            [key[0] for key, _ in ordered],           # address_sid
            [key[1] for key, _ in ordered],           # token_sid
            [entry[1] for _, entry in ordered],       # block_number
            [entry[2] for _, entry in ordered],       # tx_index
            [key[2] for key, _ in ordered],           # tx_sid
            [str(entry[0]) for _, entry in ordered],  # net_amount
            [entry[3] for _, entry in ordered],       # block_timestamp
        ],
        schema=_DAY_ROWS_SCHEMA,
    ), skipped


def load_day(
    conn: duckdb.DuckDBPyConnection, chain: ChainInfo, target_date: date
) -> int:
    """Load one day of one chain into the ledger table; returns rows inserted.

    The caller decides whether the day should be loaded; Nothing here checks 
    whether the day was already loaded, so calling this twice for the same day 
    inserts it twice."""
    
    started = time.monotonic()
    day_rows, skipped = net_day_rows(conn, chain, target_date)

    conn.register("ledger_day_rows", day_rows)
    try:
        conn.execute("BEGIN TRANSACTION")
        conn.execute("""
            INSERT INTO ledger
            SELECT address_sid, token_sid, block_number, tx_index, tx_sid,
                   net_amount, block_timestamp, ? AS partition_date
            FROM ledger_day_rows
        """, [target_date])
        record_partition(conn, chain.ledger_sid, target_date, "ledger", day_rows.num_rows,
                         process_seconds=time.monotonic() - started,
                         skipped_rows=skipped)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.unregister("ledger_day_rows")

    logger.info("Loaded %d ledger rows: %s / %s",
                day_rows.num_rows, chain.ledger_sid, target_date)
    return day_rows.num_rows


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Load one chain's raw days into the ledger table. "
                    "No date: every pending day. One date: that day only. "
                    "Two dates: pending days within the range, inclusive."
    )
    parser.add_argument("chain", help="chain id, e.g. bitcoin")
    parser.add_argument("start", nargs="?", type=date.fromisoformat,
                        help="single day, or start of a range, e.g. 2009-01-03")
    parser.add_argument("end", nargs="?", type=date.fromisoformat,
                        help="end of the range (inclusive)")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="show every day's progress on the console; "
                             "the log file keeps it either way")
    args = parser.parse_args()

    setup_logging("ledger", args.verbose, args.chain)
    chain = chains.get(args.chain)
    if chain.id != "bitcoin":
        # ETH netting must additionally deduct tx_fees from tx_signer rows,
        # or balances stay inflated and zero-balance points come out wrong.
        raise NotImplementedError("only bitcoin is supported so far")

    if args.start is not None and args.end is not None and args.end < args.start:
        parser.error(f"end {args.end} is before start {args.start}")

    end = args.end if args.end is not None else args.start

    with db.connect() as conn:
        load_pending(conn, chain, args.start, end)


if __name__ == "__main__":
    main()
