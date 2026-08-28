"""Central DuckDB connection management.

Only entry points (CLI mains, ingest(), init_db()) open a connection, with
`with db.connect() as conn:`; every function below them takes `conn` as a
parameter. This keeps transaction boundaries controllable by the caller and
the DB path in one place.
"""

from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import duckdb

from backend.config import DB_PATH, SPILL_DIR

# How much DuckDB may hold in memory before spilling to disk. Depends on the
# machine and on who else is using it.
MEMORY_LIMIT = "70GB"


@contextmanager
def connect(
    read_only: bool = False, path: Path = DB_PATH
) -> Generator[duckdb.DuckDBPyConnection]:
    """The live database unless another is named, which only rebuilding a
    database into a second file has any use for."""
    SPILL_DIR.mkdir(parents=True, exist_ok=True)
    conn = duckdb.connect(str(path), read_only=read_only)
    try:
        conn.execute(f"SET memory_limit='{MEMORY_LIMIT}'")
        conn.execute(f"SET temp_directory='{SPILL_DIR}'")
        yield conn
    finally:
        conn.close()
