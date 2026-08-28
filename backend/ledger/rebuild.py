"""Rebuild the database into a new file, sorting the chains named.

Sorting in place leaves the file at about twice the size it needs: DuckDB
never gives space back, it only reuses it. Writing everything into a fresh
file sorts and reclaims in one pass, and the old file is only ever read,
so nothing that goes wrong here can damage it.

    python -m backend.ledger.rebuild bitcoin ethereum

A chain that is not named is still copied, keeping the order it already
has. Every other table is copied as it stands. The new file takes over
only once its row counts match, and the old one is kept beside it.
"""

import argparse
import logging
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import duckdb

from backend import chains, db
from backend.chains import ChainInfo
from backend.config import DB_PATH
from backend.logsetup import setup_logging

logger = logging.getLogger(__name__)

# address_sid first is what lets a per-address read skip most of the table.
# The last three are the passbook's own order, so rows come off disk in the
# order the engine reads them.
SORT_KEY = "address_sid, token_sid, block_number, tx_index, pair_index"

REBUILT_PATH = DB_PATH.with_name(f"{DB_PATH.stem}_rebuilt{DB_PATH.suffix}")
_OLD_PREFIX = f"{DB_PATH.stem}_old_"
_OLD_TIME_FORMAT = "%Y%m%d_%H%M%S"

# The connection is opened on the new file and the live one is attached to
# it read-only, rather than the other way round: a read-only connection
# cannot attach anything writable, and this way the database being rebuilt
# is one DuckDB refuses to write to rather than one we mean not to.
_SOURCE = "source"


@contextmanager
def connect_rebuilding():
    """A connection whose own database is the new file, with the live one
    attached to it and refusing to be written to."""
    with db.connect(path=REBUILT_PATH) as conn:
        # The guarantee the unsorted copies rest on, set rather than
        # assumed: a copy with no ORDER BY keeps the order it read.
        conn.execute("SET preserve_insertion_order = true")
        conn.execute(f"ATTACH '{DB_PATH}' AS {_SOURCE} (READ_ONLY)")
        yield conn


def gigabytes(size: int) -> str:
    return f"{size / 1024 ** 3:.1f} GB"


def format_duration(seconds: float) -> str:
    """Seconds as hours, minutes and seconds, dropping the parts that are
    zero, e.g. 2h 8m 14s or 47s."""
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes}m {secs}s"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def old_path(now: datetime | None = None) -> Path:
    """Where the database being replaced goes. Named for the moment it was
    replaced, so a rebuild never writes over an earlier one's backup."""
    stamp = (now or datetime.now()).strftime(_OLD_TIME_FORMAT)
    return DB_PATH.with_name(f"{_OLD_PREFIX}{stamp}{DB_PATH.suffix}")


def old_backups() -> list[Path]:
    """Every database an earlier rebuild replaced, oldest name first."""
    return sorted(DB_PATH.parent.glob(f"{_OLD_PREFIX}*{DB_PATH.suffix}"))


def tables_of(conn: duckdb.DuckDBPyConnection) -> list[tuple[str, str, str]]:
    """Every table in the source: schema, name, and the statement that
    creates it, in a stable order.

    Read from the database rather than from a list of our own, so a table
    an older version of this project left behind is carried over instead
    of quietly disappearing. The statement comes along because a table
    made by copying a query keeps only names and types, and would leave
    every primary key and NOT NULL behind.
    """
    return conn.execute("""
        SELECT schema_name, table_name, sql FROM duckdb_tables()
        WHERE database_name = ?
        ORDER BY schema_name, table_name
    """, [_SOURCE]).fetchall()


def row_count(conn: duckdb.DuckDBPyConnection, table: str) -> int:
    return conn.execute(f"SELECT count(*) FROM {table}").fetchall()[0][0]


def unsorted_rows(conn: duckdb.DuckDBPyConnection, chain: ChainInfo) -> int:
    """How many of this chain's rows are not in sorted order yet.

    The same judgement reorder.py makes: every day loaded since the last
    reorder sits in a tail at the end of the table. A chain that has never
    been reordered is unsorted throughout.
    """
    last = conn.execute("""
        SELECT max(reordered_at) FROM ledger_reorders WHERE ledger_sid = ?
    """, [chain.ledger_sid]).fetchall()[0][0]
    return conn.execute("""
        SELECT coalesce(sum(row_count), 0) FROM loaded_partitions
        WHERE ledger_sid = ? AND table_name = 'ledger'
          AND (? IS NULL OR loaded_at > ?)
    """, [chain.ledger_sid, last, last]).fetchall()[0][0]


def copy_table(
    conn: duckdb.DuckDBPyConnection, schema: str, name: str, ddl: str, sort: bool
) -> float:
    """Copy one table into the new file, keys and all. Returns how long it
    took.

    Built from the source's own statement and then filled, rather than
    made out of the query: the short way keeps names and types and drops
    every constraint.
    """
    order = f"\nORDER BY {SORT_KEY}" if sort else ""

    started = time.monotonic()
    conn.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
    conn.execute(ddl)
    conn.execute(f"""
        INSERT INTO {schema}.{name}
        SELECT * FROM {_SOURCE}.{schema}.{name}{order}
    """)
    return time.monotonic() - started


def record_reorder(
    conn: duckdb.DuckDBPyConnection, chain: ChainInfo, seconds: float
) -> None:
    """Write down that this chain has just been sorted.

    Without it the newest reorder on record predates this rebuild, and the
    next reorder would count every day loaded since then as an unsorted
    tail and sort the whole table again for nothing.
    """
    rows, through = conn.execute(
        f"SELECT count(*), max(partition_date) FROM {chain.ledger_table}"
    ).fetchall()[0]
    conn.execute("""
        INSERT INTO ledger_reorders (
            ledger_sid, reordered_at, row_count, covered_through, process_seconds
        ) VALUES (?, ?, ?, ?, ?)
    """, [chain.ledger_sid,
          datetime.now(timezone.utc).replace(tzinfo=None),
          rows, through, seconds])


def plan(conn: duckdb.DuckDBPyConnection, sorting: list[ChainInfo]) -> set[str]:
    """Which ledgers this run would sort, and why, said out loud.

    Read from the live database before anything is written, so a run with
    nothing to sort can stop without having made a file. A chain that is
    asked for but already in order is not sorted again: it would spend
    hours arriving at the same table. A chain that is not asked for keeps
    whatever order it has, which is worth saying when that order is partly
    nothing.
    """
    to_sort = set()
    for chain_id in chains.all_ids():
        chain = chains.get(chain_id)
        unsorted = unsorted_rows(conn, chain)
        state = f"{unsorted:,} rows out of order" if unsorted else "in order"
        if chain in sorting:
            logger.info("%s: %s", chain.id, state)
            if unsorted:
                to_sort.add(chain.ledger_table)
        else:
            logger.info("%s: not asked for, %s", chain.id, state)
    return to_sort


def rebuild(
    conn: duckdb.DuckDBPyConnection,
    sorting: list[ChainInfo],
    sorted_tables: set[str],
) -> bool:
    """Write the whole database into REBUILT_PATH, sorting those tables.

    Returns False when it stopped short, in which case the new file is
    left where it is for someone to look at. The source is only read, so
    it is untouched either way.
    """
    run_started = time.monotonic()
    tables = tables_of(conn)
    logger.info("Tables to copy: %d", len(tables))

    counted: dict[str, int] = {}
    sort_seconds: dict[str, float] = {}
    for schema, name, ddl in tables:
        table = f"{schema}.{name}"
        sort = table in sorted_tables
        counted[table] = row_count(conn, f"{_SOURCE}.{table}")
        logger.info("Copying %s (%s rows)%s", table, f"{counted[table]:,}",
                    ", sorted" if sort else ", order kept as it is")
        seconds = copy_table(conn, schema, name, ddl, sort)
        logger.info("  done in %s", format_duration(seconds))
        if sort:
            sort_seconds[table] = seconds

    total = 0
    for table, expected in counted.items():
        got = row_count(conn, table)
        if got != expected:
            logger.error("Row count mismatch in %s: source %s, new file %s",
                         table, f"{expected:,}", f"{got:,}")
            logger.error("Nothing renamed. %s kept for inspection.", REBUILT_PATH)
            return False
        total += got

    # After the counting, since this adds rows of its own, and only once
    # every table is across, since it writes into one of them. A chain that
    # was already in order gets no new record: the one it has still says
    # what it says, and its tail is still empty.
    for chain in sorting:
        seconds = sort_seconds.get(chain.ledger_table)
        if seconds is not None:
            record_reorder(conn, chain, seconds)

    logger.info("Verified %d tables, %s rows in total", len(counted), f"{total:,}")
    logger.info("Rebuilt in %s", format_duration(time.monotonic() - run_started))
    return True


def swap() -> None:
    """Put the new file in the old one's place, keeping the old one."""
    earlier = old_backups()
    replaced = old_path()
    if replaced.exists():
        # Two swaps inside one second, which a rebuild taking minutes
        # cannot manage. Renaming over it would lose that backup silently.
        raise SystemExit(
            f"{replaced} already exists. The new database is ready at "
            f"{REBUILT_PATH}; move that backup away and swap them by hand."
        )
    old_size = gigabytes(DB_PATH.stat().st_size)
    new_size = gigabytes(REBUILT_PATH.stat().st_size)

    DB_PATH.rename(replaced)
    REBUILT_PATH.rename(DB_PATH)
    logger.info("Swapped: %s → %s (%s)", DB_PATH.name, replaced.name, old_size)
    logger.info("         %s → %s (%s)", REBUILT_PATH.name, DB_PATH.name, new_size)

    if earlier:
        logger.info("Earlier backups still here:")
        for path in earlier:
            logger.info("  %s (%s)", path.name, gigabytes(path.stat().st_size))
        if len(earlier) > 1:
            total = sum(path.stat().st_size for path in earlier)
            logger.info("  %s in total", gigabytes(total))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Rebuild the database into a new file, sorting the chains "
                    "named. Reclaims the space an in-place reorder cannot."
    )
    parser.add_argument("chains", nargs="+", choices=chains.all_ids(),
                        metavar="chain",
                        help=f"which chains to sort: {', '.join(chains.all_ids())}. "
                             "The rest are copied with the order they have")
    parser.add_argument("--keep", action="store_true",
                        help="leave the new file beside the old one instead of "
                             "putting it in its place")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="show every message on the console; "
                             "the log file keeps it either way")
    args = parser.parse_args()

    setup_logging("rebuild", args.verbose)
    if REBUILT_PATH.exists():
        raise SystemExit(
            f"{REBUILT_PATH} already exists, left by an earlier run. Look at "
            f"it, then move it away by hand before rebuilding again."
        )

    sorting = [chains.get(chain_id) for chain_id in dict.fromkeys(args.chains)]
    logger.info("=== rebuild %s ===", DB_PATH.name)
    logger.info("Sort key: %s", SORT_KEY)

    try:
        # Decided against the live database, before a new file exists: with
        # nothing to sort there is nothing worth writing one for.
        with db.connect(read_only=True, path=DB_PATH) as conn:
            to_sort = plan(conn, sorting)
        if not to_sort:
            logger.info("Nothing to sort. The database is left as it is.")
            return

        with connect_rebuilding() as conn:
            if not rebuild(conn, sorting, to_sort):
                raise SystemExit(1)

        if args.keep:
            logger.info("New file left at %s (%s)", REBUILT_PATH,
                        gigabytes(REBUILT_PATH.stat().st_size))
            return
        swap()
    except Exception:
        # A run of hours in the background, so the log file is where anyone
        # will look for why it stopped.
        logger.exception("Rebuild failed")
        raise


if __name__ == "__main__":
    main()
