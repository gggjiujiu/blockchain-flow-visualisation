"""Where a run's log messages go: a new file each run, plus the console.

Only entry points call setup_logging. The modules below them just do
logging.getLogger(__name__) and leave the destination to whoever started
the run.
"""

import logging
import sys
from datetime import datetime
from pathlib import Path

from backend.config import LOG_DIR

# Our loggers. "__main__" is here because a module run with -m is named that
# rather than by its real name, and its messages would otherwise reach no
# handler. Not the root logger, so the libraries' chatter stays out.
_OUR_LOGGERS = ("backend", "__main__")

_FORMAT = "%(asctime)s %(levelname)-7s %(message)s"
_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def setup_logging(name: str, verbose: bool = False, chain: str | None = None) -> Path:
    """Start this run's log file, and write to the console too.

    The file keeps everything including DEBUG; the console shows INFO and up,
    or everything when verbose. The path is printed.

    A run's file goes in a folder of its own kind, chain first: one chain's
    loading history can then be read without the other's in the way. The
    file itself is named by the start time, which the folders already place,
    so runs never overwrite each other.
    """
    directory = LOG_DIR / name if chain is None else LOG_DIR / chain / name
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"

    formatter = logging.Formatter(_FORMAT, datefmt=_TIME_FORMAT)

    to_file = logging.FileHandler(path, encoding="utf-8")
    to_file.setLevel(logging.DEBUG)
    to_file.setFormatter(formatter)

    to_console = logging.StreamHandler()
    to_console.setLevel(logging.DEBUG if verbose else logging.INFO)
    to_console.setFormatter(formatter)

    # Both get the same two handlers, so a message finds an exit whichever
    # name it was logged under. No message passes both, so nothing doubles.
    for target in _OUR_LOGGERS:
        logger = logging.getLogger(target)
        logger.setLevel(logging.DEBUG)
        # Without this a second call would double every message.
        for old in list(logger.handlers):
            logger.removeHandler(old)
            old.close()
        logger.addHandler(to_file)
        logger.addHandler(to_console)

    _log_crashes()
    print(f"Logging to {path}")
    return path


def _log_crashes() -> None:
    """Send a crash into the log file as well as to the console.

    Python hands an uncaught exception straight to stderr without telling
    logging, so a run that dies overnight leaves its reason nowhere near
    the rest of its story. Ctrl-C is left alone: a deliberate stop is not
    a crash and needs no traceback."""
    def on_uncaught(kind, value, traceback):
        if issubclass(kind, KeyboardInterrupt):
            sys.__excepthook__(kind, value, traceback)
            return
        logging.getLogger("backend").critical(
            "run died", exc_info=(kind, value, traceback)
        )

    sys.excepthook = on_uncaught
