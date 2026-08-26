"""Reads and writes the label files.

Two files per chain under LABELS_DIR: restored.jsonl holds each address's
original capitalisation, tags.jsonl holds what GraphSense said about it.
Both hold answers from a service and nothing else, so what is absent was
either never asked about or never needed asking about.

One JSON object per line, one line per address, appended as answers come
in, so a run that stops partway keeps everything it already had.

Storage only. Deciding what to look up, and what an answer means, belongs
to whoever calls this.
"""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from backend.chains import ChainInfo
from backend.config import LABELS_DIR

logger = logging.getLogger(__name__)

_ADDRESS_FIELD = "address"


def restored_path(chain: ChainInfo) -> Path:
    return LABELS_DIR / chain.id / "restored.jsonl"


def tags_path(chain: ChainInfo) -> Path:
    return LABELS_DIR / chain.id / "tags.jsonl"


def load(path: Path) -> dict[str, dict]:
    """Every record in the file, keyed by the address it answers.

    A missing file reads as nothing known yet. A repeated address keeps
    the last line, since lines are only ever appended and later ones are
    the newer answer. A line that will not parse is skipped: a run cut off
    mid-write leaves half a line, which must not cost the whole file.

    Membership is the test for "already answered". A record whose answer
    is null is still an answer and is present.
    """
    if not path.exists():
        return {}

    records: dict[str, dict] = {}
    with open(path, encoding="utf-8") as f:
        for number, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                logger.warning("Skipping unreadable line %d of %s", number, path)
                continue
            address = record.get(_ADDRESS_FIELD)
            if address is None:
                logger.warning("Skipping line %d of %s: no address", number, path)
                continue
            records[address] = record
    return records


def append(path: Path, record: dict) -> None:
    """Add one record to the end of the file, creating it if needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def restored_record(address: str, restored: str | None) -> dict:
    """One restored.jsonl line. `restored` is None when the service had no
    record of the address, which is an answer of its own.

    Only addresses the service was asked about are kept, so an address
    missing from the file was either never asked or needs no asking, and
    which of those is decided from the address itself.
    """
    return {
        _ADDRESS_FIELD: address,
        "restored": restored,
        "queried_at": _now(),
    }


def tags_record(address: str, response: dict) -> dict:
    """One tags.jsonl line: the address as the ledger spells it, and the
    service's answer word for word.

    The two spellings differ on Bitcoin, where the service is asked about
    the restored form. Keying by the ledger's spelling is what lets a
    caller find the answer with the only address it has.
    """
    return {
        _ADDRESS_FIELD: address,
        "queried_at": _now(),
        "response": response,
    }


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
