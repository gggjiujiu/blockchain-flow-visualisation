import lzma
from datetime import date, datetime, timezone
from pathlib import Path

import duckdb
import pyarrow.csv as pcsv
import pyarrow.parquet as pq

from backend.chains import ChainInfo
from backend.config import DB_PATH, PARQUET_DIR
from backend.ingestion.downloader import parse_filename
from backend.ingestion.upstream_schemas import SCHEMA_BY_TABLE

_CSV_BLOCK_SIZE_BYTES = 4 << 20  # 4 MB per streamed batch


def parquet_path(chain: ChainInfo, target_date: date, table_name: str) -> Path:
    return PARQUET_DIR / chain.id / target_date.isoformat() / f"{table_name}.parquet"


def convert_to_parquet(
    xz_path: Path, table_name: str, chain: ChainInfo, target_date: date
) -> tuple[Path, int]:
    """Stream-decompress a .csv.xz and write the daily parquet, atomically via .tmp + rename."""
    dest = parquet_path(chain, target_date, table_name)
    if dest.exists():
        print(f"Parquet already exists, skipping: {dest}")
        return dest, pq.read_metadata(dest).num_rows

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")

    column_types = {
        field.name: field.type for field in SCHEMA_BY_TABLE[table_name]
    }

    total_rows = 0
    with lzma.open(xz_path, "rb") as raw:
        reader = pcsv.open_csv(
            raw,
            read_options=pcsv.ReadOptions(block_size=_CSV_BLOCK_SIZE_BYTES),
            convert_options=pcsv.ConvertOptions(
                column_types=column_types,
                # empty spender/receiver on mint/burn rows become NULL
                strings_can_be_null=True,
            ),
        )
        with pq.ParquetWriter(tmp, reader.schema, compression="zstd") as writer:
            while True:
                try:
                    batch = reader.read_next_batch()
                except StopIteration:
                    break
                writer.write_batch(batch)
                total_rows += batch.num_rows
    tmp.replace(dest)
    return dest, total_rows


def record_partition(
    conn: duckdb.DuckDBPyConnection,
    ledger_sid: str,
    target_date: date,
    table_name: str,
    row_count: int,
    loaded_at: datetime | None = None,
) -> None:
    conn.execute("""
        INSERT OR REPLACE INTO loaded_partitions (ledger_sid, partition_date, table_name, row_count, loaded_at)
        VALUES (?, ?, ?, ?, ?)
    """, [ledger_sid, target_date, table_name, row_count,
          # naive UTC: DuckDB would convert an aware datetime to the session's
          # local timezone before storing it in a TIMESTAMP column
          loaded_at or datetime.now(timezone.utc).replace(tzinfo=None)])


def register_existing_parquets(
    tables: list[str], chain: ChainInfo, target_date: date
) -> list[str]:
    """Backfill loaded_partitions for parquets already on disk without a record
    (e.g. after a DB reset, or a crash between the parquet rename and the
    record insert). The parquet is the finished product; only the record is
    missing, so registering it avoids a pointless re-download.
    """
    registered = []

    conn = duckdb.connect(str(DB_PATH))
    try:
        for table_name in tables:
            dest = parquet_path(chain, target_date, table_name)
            if not dest.exists():
                continue
            row_count = pq.read_metadata(dest).num_rows
            # The file's mtime is when the conversion actually finished
            # (rename doesn't touch it), so the backfilled record stays true.
            loaded_at = datetime.fromtimestamp(dest.stat().st_mtime, tz=timezone.utc).replace(tzinfo=None)
            record_partition(conn, chain.ledger_sid, target_date, table_name, row_count, loaded_at)
            print(f"Registered existing parquet: {dest} ({row_count} rows)")
            registered.append(table_name)
    finally:
        conn.close()

    return registered


def convert_day(
    paths: list[Path], chain: ChainInfo, target_date: date
) -> list[str]:
    converted = []

    conn = duckdb.connect(str(DB_PATH))
    try:
        for path in paths:
            parsed = parse_filename(path.name)
            if parsed is None or parsed.table not in SCHEMA_BY_TABLE:
                print(f"Unrecognised file name: {path.name}, skipping")
                continue
            table_name = parsed.table

            print(f"Converting {path.name} to {table_name} parquet...")
            try:
                dest, row_count = convert_to_parquet(path, table_name, chain, target_date)
                record_partition(conn, chain.ledger_sid, target_date, table_name, row_count)
                print(f"Wrote {row_count} rows to {dest}")
                converted.append(table_name)
            except Exception as e:
                print(f"Failed to convert {path.name}: {e}")

    finally:
        conn.close()

    return converted
