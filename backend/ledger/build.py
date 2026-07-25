"""Load raw daily parquets into the shared passbook table (ledger).

- Per-day flow: join the three raw tables, net rows per (address, token,
  tx), insert sorted by address for fast per-address queries.
- The insert and its progress record commit in one transaction, so
  reruns never double-load a day.
- Amounts stay VARCHAR end to end; all arithmetic uses Python ints.
"""

import argparse
import time
from datetime import date

import duckdb
import pyarrow as pa

from backend import chains, db
from backend.chains import ChainInfo
from backend.partitions import RAW_TABLES, parquet_path, record_partition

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


def already_loaded(
    conn: duckdb.DuckDBPyConnection, chain: ChainInfo, target_date: date
) -> int | None:
    """Row count of the day's existing ledger record, or None if not loaded."""
    row = conn.execute("""
        SELECT row_count FROM loaded_partitions
        WHERE ledger_sid = ? AND partition_date = ? AND table_name = 'ledger'
    """, [chain.ledger_sid, target_date]).fetchone()
    return None if row is None else row[0]


def pending_dates(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    start: date | None = None,
    end: date | None = None,
) -> list[date]:
    """Days whose three raw tables are all recorded but that have no
    'ledger' record yet, optionally limited to [start, end]."""
    rows = conn.execute("""
        SELECT partition_date
        FROM loaded_partitions
        WHERE ledger_sid = ?
          AND partition_date BETWEEN COALESCE(?, DATE '0001-01-01')
                                 AND COALESCE(?, DATE '9999-12-31')
        GROUP BY partition_date
        HAVING list_has_all(list(table_name), ?)
           AND NOT list_contains(list(table_name), 'ledger')
        ORDER BY partition_date
    """, [chain.ledger_sid, start, end, list(RAW_TABLES)]).fetchall()
    return [row[0] for row in rows]


def load_pending(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    start: date | None = None,
    end: date | None = None,
) -> None:
    """Load every pending day (optionally within [start, end]) in date order.
    Days with no upstream data or already loaded are simply not pending."""
    if start is None and end is None:
        print(f"Requested: all dates ({chain.ledger_sid})")
    else:
        print(f"Requested: {start or 'beginning'} ~ {end or 'latest'} ({chain.ledger_sid})")

    dates = pending_dates(conn, chain, start, end)
    if not dates:
        print("Nothing to do: no pending days")
        return

    print(f"Pending {len(dates)} day(s): {', '.join(str(d) for d in dates)}")
    total = 0
    for target_date in dates:
        total += load_day(conn, chain, target_date)
    print(f"Done: {total} rows across {len(dates)} day(s)")


def net_day_rows(
    conn: duckdb.DuckDBPyConnection, chain: ChainInfo, target_date: date
) -> pa.Table:
    """Read one day's raw rows, net them per (address, token, tx) in Python,
    and return them sorted by (address, token, block, tx order)."""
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
    reader = conn.execute(select_sql).to_arrow_reader(_BATCH_ROWS)
    for batch in reader:
        columns = [batch.column(i).to_pylist() for i in range(batch.num_columns)]
        for address, token, tx_sid, amount, is_outflow, block_number, tx_index, ts in zip(*columns):
            if address is None:
                raise RuntimeError(
                    f"{tx_sid}: owner address is NULL; unexpected upstream data"
                )
            if block_number is None or tx_index is None or ts is None:
                raise RuntimeError(
                    f"{tx_sid}: no block context after join; "
                    f"day files for {target_date} are inconsistent"
                )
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
    )


def load_day(
    conn: duckdb.DuckDBPyConnection, chain: ChainInfo, target_date: date
) -> int:
    """Load one day of one chain into the ledger table; returns rows
    inserted. Skips (with a message) if the day is already recorded."""
    existing = already_loaded(conn, chain, target_date)
    if existing is not None:
        print(f"Already loaded ({existing} rows), skipping: "
              f"{chain.ledger_sid} / {target_date}")
        return existing

    started = time.monotonic()
    day_rows = net_day_rows(conn, chain, target_date)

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
                         process_seconds=time.monotonic() - started)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.unregister("ledger_day_rows")

    print(f"Loaded {day_rows.num_rows} ledger rows: {chain.ledger_sid} / {target_date}")
    return day_rows.num_rows


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Load one chain's raw days into the ledger table. "
                    "No date: every pending day. One date: that day only "
                    "(strict). Two dates: pending days within the range, inclusive."
    )
    parser.add_argument("chain", help="chain id, e.g. bitcoin")
    parser.add_argument("start", nargs="?", type=date.fromisoformat,
                        help="single day, or start of a range, e.g. 2009-01-03")
    parser.add_argument("end", nargs="?", type=date.fromisoformat,
                        help="end of the range (inclusive)")
    args = parser.parse_args()

    chain = chains.get(args.chain)
    if chain.id != "bitcoin":
        # ETH netting must additionally deduct tx_fees from tx_signer rows,
        # or balances stay inflated and zero-balance points come out wrong.
        raise NotImplementedError("only bitcoin is supported so far")

    if args.start is not None and args.end is not None and args.end < args.start:
        parser.error(f"end {args.end} is before start {args.start}")

    with db.connect() as conn:
        if args.start is not None and args.end is None:
            load_day(conn, chain, args.start)
        else:
            load_pending(conn, chain, args.start, args.end)


if __name__ == "__main__":
    main()
