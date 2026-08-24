"""Central DuckDB connection management.

Only entry points (CLI mains, ingest(), init_db()) open a connection, with
`with db.connect() as conn:`; every function below them takes `conn` as a
parameter. This keeps transaction boundaries controllable by the caller and
the DB path in one place.
"""

from collections.abc import Generator
from contextlib import contextmanager

import duckdb

from backend.config import DB_PATH, TMP_DIR

# DuckDB's own default is 80% of the machine's RAM, which on a shared machine
# is far more than is actually free: it then never evicts anything and keeps
# allocating until the OS refuses, which surfaces as "Out of buffer". A limit
# below what is really available makes it spill to disk instead. Spill files
# go in a directory of their own rather than beside the database file.
MEMORY_LIMIT = "60GB"
SPILL_DIR = TMP_DIR / "duckdb"


@contextmanager
def connect(read_only: bool = False) -> Generator[duckdb.DuckDBPyConnection]:
    SPILL_DIR.mkdir(parents=True, exist_ok=True)
    conn = duckdb.connect(str(DB_PATH), read_only=read_only)
    try:
        conn.execute(f"SET memory_limit='{MEMORY_LIMIT}'")
        conn.execute(f"SET temp_directory='{SPILL_DIR}'")
        yield conn
    finally:
        conn.close()
