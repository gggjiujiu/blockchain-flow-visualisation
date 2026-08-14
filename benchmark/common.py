"""Small things the benchmark scripts share."""

import sys
from datetime import datetime
from pathlib import Path

import duckdb


_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


class _Tee:
    """A stdout that stamps each line with the time and also writes to a file.

    The stamp is what makes a finished log readable afterwards: these runs
    take minutes, and knowing when each section appeared tells you which
    step was the slow one without timing it separately.

    print sends its text and its newline as separate writes, so where the
    next line begins has to be tracked between calls. Blank lines are left
    bare, since a stamp on nothing is just noise.
    """

    def __init__(self, stream, handle):
        self._stream = stream
        self._handle = handle
        self._at_line_start = True

    def write(self, text: str) -> int:
        stamped = []
        for part in text.splitlines(keepends=True):
            if self._at_line_start and part.strip():
                stamped.append(f"{datetime.now().strftime(_TIME_FORMAT)}  {part}")
            else:
                stamped.append(part)
            self._at_line_start = part.endswith("\n")
        out = "".join(stamped)
        self._handle.write(out)
        return self._stream.write(out)

    def flush(self) -> None:
        self._handle.flush()
        self._stream.flush()


def log_to(log_dir: Path, name: str) -> Path:
    """Keep a copy of everything printed from here on, and return its path.

    A run's numbers are the whole point of these scripts, so they should
    survive the terminal they were printed in. The console still shows
    them live, which matters when a run takes minutes with nothing to
    report until the end.

    The file is named by start time, so reruns sit beside each other
    instead of overwriting.
    """
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / f"{name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
    sys.stdout = _Tee(sys.stdout, path.open("w", encoding="utf-8"))
    print(f"logging to {path}")
    return path


def make_read_only(path: Path) -> None:
    """Take the write bits off a finished copy, the way chmod a-w does.

    These copies are evidence: a run months from now has to measure the
    same bytes as the run being reported. Leaving them writable invites
    a stray load or index build into one of them, and nothing would say
    it had happened.

    Only the write bits are cleared. Setting the mode outright would also
    decide who may read, which is not this function's business.
    """
    path.chmod(path.stat().st_mode & ~0o222)
    print(f"locked {path} against writes")


def scalar(conn: duckdb.DuckDBPyConnection, sql: str) -> int:
    """The single value a counting query returns.

    fetchone can hand back None, so the caller would otherwise have to
    guard every count. An aggregate always produces a row, which makes a
    None here broken data rather than an empty result.
    """
    row = conn.execute(sql).fetchone()
    if row is None:
        raise RuntimeError(f"query returned no rows: {sql[:80]}")
    return row[0]


def link_parquet(source_dir: Path, target_dir: Path) -> None:
    """Point a copy at the same raw day files as the source.

    A query reads the ledger and the day files both, so a copy is only
    usable with them beside it. They are hundreds of gigabytes and read
    only in use, so a link is right and a second copy would be waste.
    """
    source_link = source_dir / "parquet"
    if not source_link.exists():
        print("no parquet beside the source, skipping the link")
        return
    target_link = target_dir / "parquet"
    if not target_link.exists():
        target_link.symlink_to(source_link.resolve())
        print(f"linked {target_link} -> {source_link.resolve()}")
