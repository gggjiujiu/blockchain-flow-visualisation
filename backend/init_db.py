from backend import db
from backend.config import DB_PATH


# The metric columns are NULL when unknowable: backfilled records
# (register_existing_parquets) have no timings; derived stages (e.g.
# 'ledger') have no download or file sizes. process_seconds is the stage's
# own processing time: conversion for raw tables, build time for 'ledger'.
# skipped_rows counts what the day's own files could not account for, so
# an incomplete partition can be found later by asking, not by reading logs.
CREATE_LOADED_PARTITIONS_SQL = """
CREATE TABLE IF NOT EXISTS loaded_partitions (
    ledger_sid VARCHAR NOT NULL,
    partition_date DATE NOT NULL,
    table_name VARCHAR NOT NULL,
    row_count BIGINT,
    loaded_at TIMESTAMP,
    download_seconds DOUBLE,
    process_seconds DOUBLE,
    source_bytes BIGINT,
    parquet_bytes BIGINT,
    skipped_rows BIGINT,
    PRIMARY KEY (ledger_sid, partition_date, table_name)
);
"""

# Reconstructed transfer events, the engine's input.
# No PK by design: bulk-insert performance; uniqueness of
# (tx_sid, token_sid, pair_id) is enforced by post-rebuild validation
# queries instead. Chain is identified by the tx_sid prefix, so there is
# no ledger_sid column.
CREATE_TRANSFER_EVENT_SQL = """
CREATE TABLE IF NOT EXISTS transfer_event (
    tx_sid          VARCHAR NOT NULL,
    pair_id         BIGINT  NOT NULL,
    src_sid         VARCHAR,
    dst_sid         VARCHAR,
    amount          VARCHAR NOT NULL,
    token_sid       VARCHAR NOT NULL,
    event_type      VARCHAR NOT NULL,
    block_number    INTEGER NOT NULL,
    tx_index        INTEGER NOT NULL,
    block_timestamp BIGINT  NOT NULL,
    partition_date  DATE    NOT NULL
);
"""


# Passbook table, shared by all chains. One row per (address, token,
# transaction): the address's net amount, stamped with block height, tx order
# and timestamp. Amounts are VARCHAR — arithmetic happens in Python only.
# No PK by design (same rationale as transfer_event). Chain is identified by
# the address_sid/tx_sid prefix, so there is no chain column either.
CREATE_LEDGER_SQL = """
CREATE TABLE IF NOT EXISTS ledger (
    address_sid     VARCHAR NOT NULL,
    token_sid       VARCHAR NOT NULL,
    block_number    INTEGER NOT NULL,
    tx_index        INTEGER NOT NULL,
    tx_sid          VARCHAR NOT NULL,
    net_amount      VARCHAR NOT NULL,
    block_timestamp BIGINT  NOT NULL,
    partition_date  DATE    NOT NULL
);
"""


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    with db.connect() as conn:
        conn.execute(CREATE_LOADED_PARTITIONS_SQL)
        conn.execute(CREATE_TRANSFER_EVENT_SQL)
        conn.execute(CREATE_LEDGER_SQL)

        tables = conn.execute("""
            SELECT table_schema, table_name FROM information_schema.tables
            ORDER BY table_schema, table_name
        """).fetchall()
        print(f"Database initialised at: {DB_PATH}")
        print(f"Tables: {tables}")


if __name__ == "__main__":
    init_db()
