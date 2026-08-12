"""Daily-partition infrastructure shared across modules: where a partition's
parquet files live on disk, and how its processing progress is recorded in
loaded_partitions. Used by ingestion (writes the raw layer), the ledger
builder (reads it and records its own stage), and later the query engine
(opens daily files for transaction details).
"""

from datetime import date, datetime, timezone
from pathlib import Path

import duckdb

from backend.chains import ChainInfo
from backend.config import PARQUET_DIR

# The tables that make up one daily partition. The canonical list; the
# upstream parsing schemas (ingestion/upstream_schemas.py) must match it.
RAW_TABLES = ("block", "transaction", "token_transfer")


def parquet_path(chain: ChainInfo, target_date: date, table_name: str) -> Path:
    return PARQUET_DIR / chain.id / target_date.strftime("%Y/%m/%d") / f"{table_name}.parquet"


def record_partition(
    conn: duckdb.DuckDBPyConnection,
    ledger_sid: str,
    target_date: date,
    table_name: str,
    row_count: int,
    loaded_at: datetime | None = None,
    download_seconds: float | None = None,
    process_seconds: float | None = None,
    source_bytes: int | None = None,
    parquet_bytes: int | None = None,
    skipped_rows: int | None = None,
) -> None:
    conn.execute("""
        INSERT OR REPLACE INTO loaded_partitions (
            ledger_sid, partition_date, table_name, row_count, loaded_at,
            download_seconds, process_seconds, source_bytes, parquet_bytes,
            skipped_rows
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, [ledger_sid, target_date, table_name, row_count,
          # naive UTC: DuckDB would convert an aware datetime to the session's
          # local timezone before storing it in a TIMESTAMP column
          loaded_at or datetime.now(timezone.utc).replace(tzinfo=None),
          download_seconds, process_seconds, source_bytes, parquet_bytes,
          skipped_rows])
