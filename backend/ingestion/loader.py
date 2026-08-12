import logging
import lzma
import time
from datetime import date, datetime, timezone
from pathlib import Path

import duckdb
import pyarrow.csv as pcsv
import pyarrow.parquet as pq

from backend.chains import ChainInfo
from backend.ingestion.downloader import parse_filename
from backend.ingestion.upstream_schemas import SCHEMA_BY_TABLE
from backend.partitions import parquet_path, record_partition

logger = logging.getLogger(__name__)

_CSV_BLOCK_SIZE_BYTES = 4 << 20  # 4 MB per streamed batch


def convert_to_parquet(
    xz_path: Path, table_name: str, chain: ChainInfo, target_date: date
) -> tuple[Path, int]:
    """Stream-decompress a .csv.xz and write the daily parquet, atomically via .tmp + rename."""
    dest = parquet_path(chain, target_date, table_name)
    if dest.exists():
        logger.debug("Parquet already exists, skipping: %s", dest)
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


def register_existing_parquets(
    conn: duckdb.DuckDBPyConnection,
    tables: list[str],
    chain: ChainInfo,
    target_date: date,
) -> list[str]:
    """Backfill loaded_partitions for parquets already on disk without a record
    (e.g. after a DB reset, or a crash between the parquet rename and the
    record insert). The parquet is the finished product; only the record is
    missing, so registering it avoids a pointless re-download.
    """
    registered = []

    for table_name in tables:
        dest = parquet_path(chain, target_date, table_name)
        if not dest.exists():
            continue
        row_count = pq.read_metadata(dest).num_rows
        # The file's mtime is when the conversion actually finished
        # (rename doesn't touch it), so the backfilled record stays true.
        # Timings and the .xz size are gone; only the parquet size survives.
        loaded_at = datetime.fromtimestamp(dest.stat().st_mtime, tz=timezone.utc).replace(tzinfo=None)
        record_partition(conn, chain.ledger_sid, target_date, table_name, row_count,
                         loaded_at, parquet_bytes=dest.stat().st_size)
        logger.info("Registered existing parquet: %s (%d rows)", dest, row_count)
        registered.append(table_name)

    return registered


def convert_day(
    conn: duckdb.DuckDBPyConnection,
    downloads: list[tuple[Path, float | None]],
    chain: ChainInfo,
    target_date: date,
) -> list[str]:
    """Convert the day's downloaded .csv.xz files ((path, download seconds)
    pairs) and record each table with its timings and sizes. A None for the
    seconds means the file was already there and nothing was downloaded,
    and is recorded as such rather than as a download that took no time."""
    converted = []

    for path, download_seconds in downloads:
        parsed = parse_filename(path.name)
        if parsed is None or parsed.table not in SCHEMA_BY_TABLE:
            logger.warning("Unrecognised file name: %s, skipping", path.name)
            continue
        table_name = parsed.table

        logger.debug("Converting %s to %s parquet...", path.name, table_name)
        try:
            source_bytes = path.stat().st_size
            started = time.monotonic()
            dest, row_count = convert_to_parquet(path, table_name, chain, target_date)
            convert_seconds = time.monotonic() - started
            record_partition(
                conn, chain.ledger_sid, target_date, table_name, row_count,
                download_seconds=download_seconds,
                process_seconds=convert_seconds,
                source_bytes=source_bytes,
                parquet_bytes=dest.stat().st_size,
            )
            logger.debug("Wrote %d rows to %s", row_count, dest)
            converted.append(table_name)
        except Exception as e:
            logger.error("Failed to convert %s: %s", path.name, e)

    return converted
