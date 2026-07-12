"""Rebuild transfer_event rows for one day from the raw parquets (ETH pairing).

Upstream splits one transfer into two half-rows sharing a pair:
withdrawal at transfer_index 2i, deposit at 2i+1, so pair_id =
transfer_index // 2. The pairing key must include token_sid: native and
ERC-20 transfers are indexed independently, so pair_ids collide within a
transaction and joining on (tx_sid, pair_id) alone would mispair across
tokens.
"""

from datetime import date

import duckdb

from backend.chains import ChainInfo
from backend.config import DB_PATH
from backend.ingestion.loader import parquet_path, record_partition


def _scalar(conn: duckdb.DuckDBPyConnection, sql: str, params: list) -> int:
    row = conn.execute(sql, params).fetchone()
    if row is None:  # aggregate queries always return one row
        raise RuntimeError(f"query returned no rows: {sql[:80]}")
    return row[0]


def rebuild_day(chain: ChainInfo, target_date: date, force: bool = False) -> int:
    """Pair the day's half-rows into transfer_event rows. Returns rows inserted.

    Skips days already recorded in loaded_partitions; pass force=True to
    redo them (e.g. after changing the rebuild SQL). DELETE (this day, this
    chain) + INSERT + progress record run in one transaction, so a failed
    rebuild leaves no half-written day behind.
    """
    token_transfer = parquet_path(chain, target_date, "token_transfer")
    transaction = parquet_path(chain, target_date, "transaction")
    block = parquet_path(chain, target_date, "block")
    for path in (token_transfer, transaction, block):
        if not path.exists():
            raise FileNotFoundError(f"missing parquet, run ingest first: {path}")

    insert_sql = f"""
        INSERT INTO transfer_event (
            tx_sid, pair_id, src_sid, dst_sid, amount, token_sid,
            event_type, block_number, tx_index, block_timestamp, partition_date
        )
        WITH withdrawals AS (
            SELECT
                tx_sid,
                token_sid,
                transfer_index // 2 AS pair_id,
                spender_address_sid AS src_sid,
                amount
            FROM read_parquet('{token_transfer}')
            WHERE category IN ('withdrawal', 'burn')
        ),
        deposits AS (
            SELECT
                tx_sid,
                token_sid,
                transfer_index // 2 AS pair_id,
                receiver_address_sid AS dst_sid,
                amount
            FROM read_parquet('{token_transfer}')
            WHERE category IN ('deposit', 'mint')
        ),
        paired AS (
            SELECT
                COALESCE(w.tx_sid, d.tx_sid) AS tx_sid,
                COALESCE(w.pair_id, d.pair_id) AS pair_id,
                w.src_sid,
                d.dst_sid,
                COALESCE(w.amount, d.amount) AS amount,
                COALESCE(w.token_sid, d.token_sid) AS token_sid,
                CASE
                    WHEN w.tx_sid IS NULL THEN 'mint'
                    WHEN d.tx_sid IS NULL THEN 'burn'
                    ELSE 'transfer'
                END AS event_type
            FROM withdrawals w
            FULL OUTER JOIN deposits d
                ON  w.tx_sid    = d.tx_sid
                AND w.token_sid = d.token_sid
                AND w.pair_id   = d.pair_id
        )
        SELECT
            p.tx_sid,
            p.pair_id,
            p.src_sid,
            p.dst_sid,
            p.amount,
            p.token_sid,
            p.event_type,
            b.block_number,
            tx.tx_index,
            b.timestamp AS block_timestamp,
            ? AS partition_date
        FROM paired p
        LEFT JOIN read_parquet('{transaction}') tx ON p.tx_sid = tx.tx_sid
        LEFT JOIN read_parquet('{block}') b ON tx.block_sid = b.block_sid
    """

    conn = duckdb.connect(str(DB_PATH))
    try:
        if not force:
            done = conn.execute("""
                SELECT row_count FROM loaded_partitions
                WHERE ledger_sid = ? AND partition_date = ? AND table_name = 'transfer_event'
            """, [chain.ledger_sid, target_date]).fetchone()
            if done is not None:
                print(f"Already rebuilt ({done[0]} rows), skipping: "
                      f"{chain.ledger_sid} / {target_date}")
                return done[0]

        conn.execute("BEGIN TRANSACTION")
        conn.execute("""
            DELETE FROM transfer_event
            WHERE partition_date = ? AND starts_with(tx_sid, ?)
        """, [target_date, f"{chain.sid_prefix}_"])
        inserted = _scalar(conn, insert_sql, [target_date])
        record_partition(conn, chain.ledger_sid, target_date, "transfer_event", inserted)
        conn.execute("COMMIT")
        return inserted
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def validate_day(chain: ChainInfo, target_date: date) -> bool:
    """Run the three post-rebuild checks; print a report and return overall pass."""
    prefix = f"{chain.sid_prefix}_"
    token_transfer = parquet_path(chain, target_date, "token_transfer")

    conn = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        # 1. Uniqueness of the dedup key (no PK on the table by design).
        duplicate_keys = _scalar(conn, """
            SELECT COUNT(*) FROM (
                SELECT tx_sid, token_sid, pair_id
                FROM transfer_event
                WHERE partition_date = ? AND starts_with(tx_sid, ?)
                GROUP BY tx_sid, token_sid, pair_id
                HAVING COUNT(*) > 1
            )
        """, [target_date, prefix])

        # 2. Completeness: a NULL block_timestamp means the transaction/block
        # context failed to join, i.e. the upstream day files are inconsistent.
        null_timestamps = _scalar(conn, """
            SELECT COUNT(*) FROM transfer_event
            WHERE partition_date = ? AND starts_with(tx_sid, ?)
              AND block_timestamp IS NULL
        """, [target_date, prefix])

        # 3. Reconciliation: a transfer consumes two half-rows, mint/burn one
        # each, so the weighted event count must equal the raw half-row count.
        by_type = dict(conn.execute("""
            SELECT event_type, COUNT(*) FROM transfer_event
            WHERE partition_date = ? AND starts_with(tx_sid, ?)
            GROUP BY event_type
        """, [target_date, prefix]).fetchall())
        raw_half_rows = _scalar(
            conn, f"SELECT COUNT(*) FROM read_parquet('{token_transfer}')", []
        )
    finally:
        conn.close()

    accounted = (
        2 * by_type.get("transfer", 0)
        + by_type.get("mint", 0)
        + by_type.get("burn", 0)
    )

    checks = [
        ("uniqueness: duplicate (tx_sid, token_sid, pair_id) keys", duplicate_keys, 0),
        ("completeness: NULL block_timestamp rows", null_timestamps, 0),
        ("reconciliation: 2*transfer + mint + burn - raw half-rows", accounted - raw_half_rows, 0),
    ]

    print(f"\n=== Validation for {chain.ledger_sid} / {target_date} ===")
    print(f"events by type: {by_type}, raw half-rows: {raw_half_rows}")
    all_passed = True
    for name, actual, expected in checks:
        passed = actual == expected
        all_passed = all_passed and passed
        print(f"{'PASS' if passed else 'FAIL'}  {name}: {actual}")
    return all_passed


if __name__ == "__main__":
    from backend import chains

    chain = chains.get("ethereum")
    target_date = date(2026, 1, 1)

    inserted = rebuild_day(chain, target_date)
    print(f"Rebuilt {inserted} transfer events for {chain.ledger_sid} / {target_date}")

    ok = validate_day(chain, target_date)
    print("\nAll checks passed!" if ok else "\nSome checks FAILED — inspect before proceeding.")
