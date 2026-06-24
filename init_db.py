from pathlib import Path

import duckdb

from config import DB_PATH


CREATE_LOADED_PARTITIONS_SQL = """
CREATE TABLE IF NOT EXISTS loaded_partitions (
    ledger_sid VARCHAR NOT NULL,
    partition_date DATE NOT NULL,
    table_name VARCHAR NOT NULL,
    row_count BIGINT,
    loaded_at TIMESTAMP,
    PRIMARY KEY (ledger_sid, partition_date, table_name)
);
"""

CREATE_ABSTRACT_TOKEN_TRANSFER_SQL = """
CREATE TABLE IF NOT EXISTS abstract_token_transfer (
    transfer_sid VARCHAR PRIMARY KEY,
    transfer_index INTEGER NOT NULL,
    amount HUGEINT NOT NULL,
    category VARCHAR NOT NULL,
    tx_sid VARCHAR NOT NULL,
    spender_address_sid VARCHAR,
    receiver_address_sid VARCHAR,
    token_sid VARCHAR NOT NULL
);
"""

CREATE_ABSTRACT_BLOCK_SQL = """
CREATE TABLE IF NOT EXISTS abstract_block (
    block_sid VARCHAR PRIMARY KEY,
    block_number INTEGER NOT NULL,
    timestamp BIGINT NOT NULL,
    block_hash VARCHAR NOT NULL,
    parent_hash VARCHAR,
    ledger_sid VARCHAR NOT NULL
);
"""

CREATE_ABSTRACT_TRANSACTION_SQL = """
CREATE TABLE IF NOT EXISTS abstract_transaction (
    tx_sid VARCHAR PRIMARY KEY,
    tx_hash VARCHAR NOT NULL,
    block_sid VARCHAR NOT NULL,
    tx_index INTEGER NOT NULL,
    tx_fees HUGEINT NOT NULL,
    tx_signer VARCHAR,
    ledger_sid VARCHAR NOT NULL
);
"""

CREATE_TRANSFER_WITH_CONTEXT_VIEW_SQL = """
CREATE VIEW IF NOT EXISTS transfer_with_context AS
SELECT
    t.transfer_sid,
    t.transfer_index,
    t.amount,
    t.category,
    t.tx_sid,
    t.spender_address_sid,
    t.receiver_address_sid,
    t.token_sid,
    tx.tx_hash,
    tx.ledger_sid,
    b.block_number,
    tx.tx_index,
    b.timestamp
FROM abstract_token_transfer t
JOIN abstract_transaction tx ON t.tx_sid = tx.tx_sid
JOIN abstract_block b ON tx.block_sid = b.block_sid;
"""

def init_db(db_path: Path = DB_PATH) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(str(db_path))
    try:
        con.execute(CREATE_ABSTRACT_TOKEN_TRANSFER_SQL)
        con.execute(CREATE_ABSTRACT_BLOCK_SQL)
        con.execute(CREATE_ABSTRACT_TRANSACTION_SQL)
        con.execute(CREATE_LOADED_PARTITIONS_SQL)
        con.execute(CREATE_TRANSFER_WITH_CONTEXT_VIEW_SQL)

        tables = con.execute("SHOW TABLES").fetchall()
        print(f"Database initialised at: {db_path}")
        print(f"Tables: {tables}")
    finally:
        con.close()


if __name__ == "__main__":
    init_db()