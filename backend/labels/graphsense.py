"""Client for the GraphSense tag API hosted by Iknaio.

Fetches tag summaries in bulk and hands back what the service said, field
for field. Deciding what a summary means is somebody else's job.
"""

import logging
import time

import requests

from backend.chains import ChainInfo
from backend.config import GRAPHSENSE_API_KEY, GRAPHSENSE_MAX_REQUESTS

logger = logging.getLogger(__name__)

BASE_URL = "https://api.iknaio.com"

# The service caps a bulk request at 10,000 addresses and the body at
# 8 MiB. That many addresses come to well under the size cap, so the count
# is the limit that applies.
MAX_ADDRESSES_PER_REQUEST = 10_000

_RETRY_ATTEMPTS = 4
_RETRY_BACKOFF_BASE_S = 1.0
_TIMEOUT_S = (10, 120)  # (connect, read). Without these a dead connection hangs forever

_RETRYABLE_ERRORS = (
    requests.ConnectionError,
    requests.Timeout,
    requests.exceptions.ChunkedEncodingError,
)

# Every summary carries back the address it was asked about. Results do not
# come back in request order, so this field is the only safe way to pair
# them up.
REQUEST_ADDRESS_FIELD = "_request_address"


class QuotaExceeded(RuntimeError):
    """Raised when a process asks for more requests than it is allowed."""


class RequestBudget:
    """Counts requests and refuses to go past a ceiling. One per run, so
    the count is what that run spent."""

    def __init__(self, limit: int = GRAPHSENSE_MAX_REQUESTS) -> None:
        self.limit = limit
        self.spent = 0

    def take(self) -> None:
        if self.spent >= self.limit:
            raise QuotaExceeded(
                f"already sent {self.spent} requests, limit is {self.limit}"
            )
        self.spent += 1


def fetch_tag_summaries(
    chain: ChainInfo,
    addresses: list[str],
    budget: RequestBudget | None = None,
) -> list[dict]:
    """Tag summaries for the given addresses, as the service returned them.

    Addresses must already be in the form the service expects: Bitcoin's
    original capitalisation restored, Ethereum's left as it is. Longer
    lists are split across several requests.

    Every address asked about comes back, including ones with no tags at
    all, which arrive as tag_count 0 with an empty label_summary and no
    best_label key. Results are in no particular order; each carries the
    address it answers in _request_address.
    """
    if not addresses:
        return []
    if GRAPHSENSE_API_KEY is None:
        raise RuntimeError(
            "GRAPHSENSE_API_KEY is not set, so labels cannot be fetched"
        )

    budget = budget if budget is not None else RequestBudget()
    summaries = []
    for start in range(0, len(addresses), MAX_ADDRESSES_PER_REQUEST):
        batch = addresses[start:start + MAX_ADDRESSES_PER_REQUEST]
        summaries.extend(_fetch_batch(chain, batch, budget))
    return summaries


def _fetch_batch(
    chain: ChainInfo, addresses: list[str], budget: RequestBudget
) -> list[dict]:
    url = f"{BASE_URL}/{chain.graphsense}/bulk.json/get_tag_summary_by_address"
    body = {"address": addresses, "include_best_cluster_tag": True}
    headers = {
        "accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": GRAPHSENSE_API_KEY,
    }

    last_error: Exception | None = None
    for attempt in range(_RETRY_ATTEMPTS):
        budget.take()
        try:
            response = requests.post(
                url, json=body, headers=headers,
                params={"num_pages": 1}, timeout=_TIMEOUT_S,
            )
            response.raise_for_status()
            summaries = response.json()
            logger.info("Fetched %d tag summaries for %d addresses",
                        len(summaries), len(addresses))
            return summaries
        except _RETRYABLE_ERRORS as e:
            last_error = e
            delay = _RETRY_BACKOFF_BASE_S * (2 ** attempt)
            logger.warning("Tag request failed (%s), retrying in %.0fs", e, delay)
            time.sleep(delay)

    raise RuntimeError(
        f"tag request failed after {_RETRY_ATTEMPTS} attempts"
    ) from last_error


def by_request_address(summaries: list[dict]) -> dict[str, dict]:
    """The summaries keyed by the address each one answers.

    Summaries missing the field are dropped with a warning: without it
    there is no way to tell whose answer it is, and guessing by position
    would silently attach a label to the wrong address.
    """
    keyed = {}
    for summary in summaries:
        address = summary.get(REQUEST_ADDRESS_FIELD)
        if address is None:
            logger.warning("Tag summary without %s, dropping it",
                           REQUEST_ADDRESS_FIELD)
            continue
        keyed[address] = summary
    return keyed
