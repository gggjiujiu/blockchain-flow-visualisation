"""Central DuckDB connection management.

Only entry points (CLI mains, ingest(), init_db()) open a connection, with
`with db.connect() as conn:`; every function below them takes `conn` as a
parameter. This keeps transaction boundaries controllable by the caller and
the DB path in one place.
"""

from collections.abc import Iterator
from contextlib import contextmanager

import duckdb

from backend.config import DB_PATH


@contextmanager
def connect(read_only: bool = False) -> Iterator[duckdb.DuckDBPyConnection]:
    conn = duckdb.connect(str(DB_PATH), read_only=read_only)
    try:
        yield conn
    finally:
        conn.close()
