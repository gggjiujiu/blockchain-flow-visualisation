from backend import chains, db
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

# One row per reorder run. New rows always land at the end of the table,
# so every load after a sort leaves an unsorted tail. row_count and
# covered_through say what the last sort covered, so the next run can
# report how much has piled up since. process_seconds times the sort,
# not the whole run.
CREATE_LEDGER_REORDERS_SQL = """
CREATE TABLE IF NOT EXISTS ledger_reorders (
    ledger_sid VARCHAR NOT NULL,
    reordered_at TIMESTAMP NOT NULL,
    row_count BIGINT NOT NULL,
    covered_through DATE,
    process_seconds DOUBLE,
    PRIMARY KEY (ledger_sid, reordered_at)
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


# One address's passbook: every move of one token in and out, in order. One
# table per chain, same columns, so the engine reads both the same way.
# pair_index pairs up the sender's row and the receiver's row of one transfer
# inside an Ethereum transaction, which can hold several transfers. Bitcoin
# nets a transaction into a single row and has no use for it, so it is 0.
# Amounts are VARCHAR because they outgrow every numeric type; arithmetic
# happens in Python. No primary key: it would only slow the daily loading down.
CREATE_LEDGER_SQL = """
CREATE TABLE IF NOT EXISTS {table} (
    address_sid     VARCHAR NOT NULL,
    token_sid       VARCHAR NOT NULL,
    block_number    INTEGER NOT NULL,
    tx_index        INTEGER NOT NULL,
    pair_index      INTEGER NOT NULL,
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
        conn.execute(CREATE_LEDGER_REORDERS_SQL)
        # conn.execute(CREATE_TRANSFER_EVENT_SQL)

        for chain_id in chains.all_ids():
            chain = chains.get(chain_id)
            conn.execute(f"CREATE SCHEMA IF NOT EXISTS {chain.id}")
            conn.execute(CREATE_LEDGER_SQL.format(table=chain.ledger_table))

        tables = conn.execute("""
            SELECT table_schema, table_name FROM information_schema.tables
            ORDER BY table_schema, table_name
        """).fetchall()
        print(f"Database initialised at: {DB_PATH}")
        print(f"Tables: {tables}")


if __name__ == "__main__":
    init_db()
