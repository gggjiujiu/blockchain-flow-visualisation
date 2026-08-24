"""Client for the upstream FairOnChain dump server (files.deepmining.ch):
login, directory listing, file download, and upstream file-name parsing.
"""

import logging
import re
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import requests

from backend.config import CSV_STAGING_DIR

logger = logging.getLogger(__name__)


BASE_URL = "https://files.deepmining.ch"
LOGIN_URL = f"{BASE_URL}/api/login"
HEADERS = {
    "User-Agent": "curl/7.81.0",
}

# Upstream daily-file naming: <chain>__abstract_<table>__<block_start>_to_<block_end>.csv.xz
# The single place that knows this convention; everything downstream uses
# the parsed logical table name ("block", "transaction", "token_transfer").
_DAILY_FILE_RE = re.compile(r"^([a-z]+)__abstract_(\w+?)__(\d+)_to_(\d+)\.csv\.xz$")

_RETRY_ATTEMPTS = 4
_RETRY_BACKOFF_BASE_S = 1.0
_TIMEOUT_S = (10, 60)  # (connect, read). Without these a dead connection hangs forever

# The server's tokens last about two hours, which is shorter than a run
# that loads several years. Nothing announces the expiry: requests just
# start coming back 401. Renewing early costs one cheap request and keeps
# that from happening at all.
_TOKEN_MAX_AGE_S = 90 * 60

# Transient network errors worth retrying. HTTPError (e.g. 404) is permanent
# and deliberately not in this list: it raises immediately.
_RETRYABLE_ERRORS = (
    requests.ConnectionError,
    requests.Timeout,
    requests.exceptions.ChunkedEncodingError,
)


def get_token() -> str:
    response = requests.post(
        LOGIN_URL,
        json={"username": "", "password": "", "recaptcha": ""},
        headers={
            **HEADERS,
            "Content-Type": "application/json",
        },
        timeout=_TIMEOUT_S,
    )
    response.raise_for_status()
    return response.text.strip()


class Token:
    """The upstream credential, fetched on first use and replaced when it
    ages out or the server rejects it."""

    def __init__(self) -> None:
        self._value: str | None = None
        self._fetched_at = 0.0

    @property
    def value(self) -> str:
        if self._value is None or time.monotonic() - self._fetched_at > _TOKEN_MAX_AGE_S:
            self.renew()
        assert self._value is not None
        return self._value

    def renew(self) -> str:
        """Fetch a fresh token, whatever the state of the old one."""
        self._value = get_token()
        self._fetched_at = time.monotonic()
        logger.info("Fetched a new upstream token")
        return self._value


def _is_unauthorised(error: requests.HTTPError) -> bool:
    return error.response is not None and error.response.status_code == 401


def list_files(token: Token, chain: str, target_date: date) -> list[dict]:
    url = f"{BASE_URL}/api/resources/{chain}/unified/{target_date.strftime('%Y/%m/%d')}/"
    response = _listing(url, token)
    if response.status_code == 401:
        logger.warning("Listing %s rejected the token, renewing", target_date)
        token.renew()
        response = _listing(url, token)
    response.raise_for_status()
    return response.json()["items"]


def _listing(url: str, token: Token) -> requests.Response:
    return requests.get(url, headers={**HEADERS, "X-Auth": token.value},
                        timeout=_TIMEOUT_S)


@dataclass(frozen=True)
class ParsedFilename:
    chain: str
    table: str  # logical short name: "block", "transaction", "token_transfer"
    block_start: int
    block_end: int


def parse_filename(name: str) -> ParsedFilename | None:
    m = _DAILY_FILE_RE.match(name)
    if m is None:
        return None
    chain, table, start, end = m.groups()
    return ParsedFilename(chain, table, int(start), int(end))


def filter_files(items: list[dict], tables: list[str]) -> list[dict]:
    wanted = set(tables)
    matched = []
    for item in items:
        parsed = parse_filename(item["name"])
        if parsed is not None and parsed.table in wanted:
            matched.append(item)
    return matched


def download_file(
    token: Token, chain: str, target_date: date, filename: str
) -> tuple[Path, bool]:
    """The file, and whether it had to be fetched. A caller timing the
    download needs to know, or a file that was already there looks like
    an impossibly fast one."""
    dest_dir = CSV_STAGING_DIR / chain / target_date.strftime("%Y/%m/%d")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / filename

    # The final name only ever exists complete (.part + rename below), so an
    # existing file can be reused — e.g. a rerun after a failed conversion.
    if dest.exists():
        logger.debug("Already downloaded, skipping: %s", dest)
        return dest, False

    part = dest.with_suffix(dest.suffix + ".part")

    last_error: Exception | None = None
    for attempt in range(_RETRY_ATTEMPTS):
        if attempt > 0:
            backoff = _RETRY_BACKOFF_BASE_S * 2 ** (attempt - 1)
            logger.warning("Retrying in %.0fs (attempt %d/%d)...",
                           backoff, attempt + 1, _RETRY_ATTEMPTS)
            time.sleep(backoff)
        # The URL carries the token, so it is rebuilt each time round: a retry
        # after a renewal would otherwise send the dead one again.
        url = (
            f"{BASE_URL}/api/raw/{chain}/unified"
            f"/{target_date.strftime('%Y/%m/%d')}/{filename}"
            f"?auth={token.value}&inline=true"
        )
        try:
            response = requests.get(url, headers=HEADERS, stream=True, timeout=_TIMEOUT_S)
            response.raise_for_status()
            with open(part, "wb") as f:  # "wb": each attempt restarts from scratch
                for chunk in response.iter_content(chunk_size=8192):
                    f.write(chunk)
            part.replace(dest)
            logger.debug("Downloaded: %s", dest)
            return dest, True
        except requests.HTTPError as e:
            # Only 401 is worth another go, and only after a new token.
            # Every other status says the file is not coming, and 404 in
            # particular is normal on days upstream has nothing for.
            if not _is_unauthorised(e):
                raise
            last_error = e
            logger.warning("Download of %s rejected the token, renewing", filename)
            token.renew()
        except _RETRYABLE_ERRORS as e:
            last_error = e
            logger.warning("Download failed (%s): %s", type(e).__name__, filename)

    raise RuntimeError(
        f"download failed after {_RETRY_ATTEMPTS} attempts: {filename}"
    ) from last_error


def download_day(
    token: Token, chain: str, target_date: date, tables: list[str]
) -> list[tuple[Path, float | None]]:
    """Download the day's matching files; returns (path, seconds) per file.
    A file that was already there is reused and its time comes back None:
    nothing was downloaded, so there is no download to time."""
    items = list_files(token, chain, target_date)
    matched = filter_files(items, tables)

    if not matched:
        logger.warning("No files found for %s / %s", chain, target_date)
        return []

    downloaded = []
    for item in matched:
        logger.debug("Downloading: %s", item["name"])
        started = time.monotonic()
        path, fetched = download_file(token, chain, target_date, item["name"])
        downloaded.append((path, time.monotonic() - started if fetched else None))

    return downloaded
