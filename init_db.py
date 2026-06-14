from pathlib import Path

import duckdb


PROJECT_ROOT = Path(__file__).resolve().parent
DATA_DIR = PROJECT_ROOT.parent / "data"
DB_PATH = DATA_DIR / "db" / "blockchain_sankey.duckdb"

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

def init_db(db_path: Path = DB_PATH) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(str(db_path))
    try:
        con.execute(CREATE_ABSTRACT_TOKEN_TRANSFER_SQL)
        con.execute(CREATE_ABSTRACT_BLOCK_SQL)
        con.execute(CREATE_ABSTRACT_TRANSACTION_SQL)
        con.execute(CREATE_LOADED_PARTITIONS_SQL)

        tables = con.execute("SHOW TABLES").fetchall()
        print(f"Database initialised at: {db_path}")
        print(f"Tables: {tables}")
    finally:
        con.close()


if __name__ == "__main__":
    init_db()