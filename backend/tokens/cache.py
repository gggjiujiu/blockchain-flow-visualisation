"""Reads and writes the token metadata file.

One file per chain under TOKENS_DIR: tokens.jsonl holds what GeckoTerminal
said about a contract address. Holds answers from the service and nothing
else, so what is absent was either never asked about or never needed
asking about.

One JSON object per line, one line per token, appended as answers come in,
so a run that stops partway keeps everything it already had.

Storage only. Deciding what to look up, and what an answer means, belongs
to whoever calls this.
"""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from backend.chains import ChainInfo
from backend.config import TOKENS_DIR

logger = logging.getLogger(__name__)

_ADDRESS_FIELD = "address"


def tokens_path(chain: ChainInfo) -> Path:
    return TOKENS_DIR / chain.id / "tokens.jsonl"


def load(path: Path) -> dict[str, dict]:
    """Every record in the file, keyed by the contract address it answers.

    A missing file reads as nothing known yet. A repeated address keeps
    the last line, since lines are only ever appended and later ones are
    the newer answer. A line that will not parse is skipped: a run cut off
    mid-write leaves half a line, which must not cost the whole file.

    Membership is the test for "already answered". A record for a token
    the service never heard of is still an answer and is present.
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


def token_record(address: str, response: dict) -> dict:
    """One tokens.jsonl line: the contract address as the ledger spells
    it, and the service's answer word for word, 200 or 404 alike."""
    return {
        _ADDRESS_FIELD: address,
        "queried_at": _now(),
        "response": response,
    }


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
