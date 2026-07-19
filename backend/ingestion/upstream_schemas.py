"""PyArrow schemas for the daily tables from the upstream FairOnChain dumps
(files.deepmining.ch), keyed by logical table name.

Logical names (block / transaction / token_transfer) are used everywhere
internally: parquet file names, loaded_partitions records, pending-table
checks. Mapping from upstream file names to these logical names lives in
downloader.parse_filename, the single place that knows upstream naming.

amount / tx_fees stay strings: junk-token amounts exceed DECIMAL(38).
"""

import pyarrow as pa

from backend.partitions import RAW_TABLES


SCHEMA_BY_TABLE: dict[str, pa.Schema] = {
    "block": pa.schema([
        ("block_sid", pa.string()),
        ("block_number", pa.int64()),
        ("timestamp", pa.int64()),
        ("block_hash", pa.string()),
        ("parent_hash", pa.string()),
        ("ledger_sid", pa.string()),
    ]),
    "transaction": pa.schema([
        ("tx_sid", pa.string()),
        ("tx_hash", pa.string()),
        ("block_sid", pa.string()),
        ("tx_index", pa.int64()),
        ("tx_fees", pa.string()),
        ("tx_signer", pa.string()),
        ("ledger_sid", pa.string()),
    ]),
    "token_transfer": pa.schema([
        ("transfer_sid", pa.string()),
        ("transfer_index", pa.int64()),
        ("amount", pa.string()),
        ("category", pa.string()),
        ("tx_sid", pa.string()),
        ("spender_address_sid", pa.string()),
        ("receiver_address_sid", pa.string()),
        ("token_sid", pa.string()),
    ]),
}

# Catch a rename/typo at import time instead of mid-ingest.
assert set(SCHEMA_BY_TABLE) == set(RAW_TABLES), \
    f"schema tables {sorted(SCHEMA_BY_TABLE)} != RAW_TABLES {sorted(RAW_TABLES)}"
