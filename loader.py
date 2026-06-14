import lzma
import tempfile
from datetime import date, datetime
from pathlib import Path

import duckdb

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "db" / "blockchain_sankey.duckdb"

TABLE_COLUMNS = {
    "abstract_token_transfer": {
        "transfer_sid": "VARCHAR",
        "transfer_index": "INTEGER",
        "amount": "HUGEINT",
        "category": "VARCHAR",
        "tx_sid": "VARCHAR",
        "spender_address_sid": "VARCHAR",
        "receiver_address_sid": "VARCHAR",
        "token_sid": "VARCHAR",
    },
    "abstract_block": {
        "block_sid": "VARCHAR",
        "block_number": "INTEGER",
        "timestamp": "BIGINT",
        "block_hash": "VARCHAR",
        "parent_hash": "VARCHAR",
        "ledger_sid": "VARCHAR",
    },
    "abstract_transaction": {
        "tx_sid": "VARCHAR",
        "tx_hash": "VARCHAR",
        "block_sid": "VARCHAR",
        "tx_index": "INTEGER",
        "tx_fees": "HUGEINT",
        "tx_signer": "VARCHAR",
        "ledger_sid": "VARCHAR",
    },
}


def get_table_name(filename: str) -> str | None:
    for table_name in TABLE_COLUMNS:
        if table_name in filename:
            return table_name
    return None


def load_file(conn: duckdb.DuckDBPyConnection, path: Path, table_name: str) -> int:
    columns = TABLE_COLUMNS[table_name]
    
    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False, dir=path.parent) as tmp:
        tmp_path = Path(tmp.name)
        with lzma.open(path, "rb") as f_in:
            tmp.write(f_in.read())
    
    try:
        before_row = conn.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()
        before = before_row[0] if before_row is not None else 0
        conn.execute(f"""
            INSERT INTO {table_name}
            SELECT * FROM read_csv(?, columns={columns})
        """, [str(tmp_path)])
        after_row = conn.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()
        after = after_row[0] if after_row is not None else 0
        return after - before
    finally:
        tmp_path.unlink()


def record_partition(
    conn: duckdb.DuckDBPyConnection,
    ledger_sid: str,
    target_date: date,
    table_name: str,
    row_count: int,
) -> None:
    conn.execute("""
        INSERT INTO loaded_partitions (ledger_sid, partition_date, table_name, row_count, loaded_at)
        VALUES (?, ?, ?, ?, ?)
    """, [ledger_sid, target_date, table_name, row_count, datetime.now()])


def load_day(paths: list[Path], ledger_sid: str, target_date: date) -> list[str]:
    loaded = []

    conn = duckdb.connect(str(DB_PATH))
    try:
        for path in paths:
            table_name = get_table_name(path.name)
            if table_name is None:
                print(f"Unknown table for file: {path.name}, skipping")
                continue

            print(f"Loading {path.name} into {table_name}...")
            try:
                conn.execute("BEGIN TRANSACTION")
                row_count = load_file(conn, path, table_name)
                record_partition(conn, ledger_sid, target_date, table_name, row_count)
                conn.execute("COMMIT")
                print(f"Loaded {row_count} rows into {table_name}")
                loaded.append(table_name)
            except Exception as e:
                conn.execute("ROLLBACK")
                print(f"Failed to load {path.name}: {e}")

    finally:
        conn.close()

    return loaded


if __name__ == "__main__":
    paths = [
        Path("/bulk/[username]/data/tmp/bitcoin/2026/01/01/bitcoin__abstract_token_transfer__930341_to_930491.csv.xz"),
    ]
    loaded = load_day(paths, "bitcoin-mainnet", date(2026, 1, 1))
    print(f"Loaded tables: {loaded}")