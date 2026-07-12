from pathlib import Path

import duckdb

from backend.config import DB_PATH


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


def init_db(db_path: Path = DB_PATH) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(str(db_path))
    try:
        con.execute(CREATE_LOADED_PARTITIONS_SQL)
        con.execute(CREATE_TRANSFER_EVENT_SQL)

        tables = con.execute("SHOW TABLES").fetchall()
        print(f"Database initialised at: {db_path}")
        print(f"Tables: {tables}")
    finally:
        con.close()


if __name__ == "__main__":
    init_db()
