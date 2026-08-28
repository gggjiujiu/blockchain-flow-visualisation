"""Client for GeckoTerminal's keyless token endpoint.

Fetches one token's metadata and hands back what the service said, 200 or
404 alike. Deciding what the answer means is somebody else's job.
"""

import logging
import time

import requests

from backend.chains import ChainInfo

logger = logging.getLogger(__name__)

BASE_URL = "https://api.geckoterminal.com/api/v2"

# The shared IP-based pool GeckoTerminal endpoints draw from allows about
# 10 requests a minute; a busier CoinGecko endpoint would allow more, but
# this project only ever calls this one. A short, bounded retry follows
# their own advice to back off on 429 without making a query wait long:
# this call runs inside a user's request rather than an offline batch, so
# it cannot afford firstbits.py's much longer backoff.
_RETRY_ATTEMPTS = 3
_RETRY_BACKOFF_BASE_S = 2.0

_TIMEOUT_S = (10, 30)  # (connect, read). Without these a dead connection hangs forever

_RETRYABLE_ERRORS = (
    requests.ConnectionError,
    requests.Timeout,
    requests.exceptions.ChunkedEncodingError,
)

# The two statuses that answer the question asked, one way or the other.
# Anything else, including 429, is treated as the service not answering.
_ANSWERED = (200, 404)


class Unreachable(RuntimeError):
    """Raised when the service will not answer, so a caller never mistakes
    a rate limit or a dropped connection for the token not existing."""


def fetch_token_info(chain: ChainInfo, contract_address: str) -> dict:
    """The service's parsed answer for one token, 200 or 404 alike.

    contract_address is matched case-insensitively; lower case is used to
    match how the ledger spells it. Raises Unreachable after a short retry
    if the service never gives a definitive answer.
    """
    url = f"{BASE_URL}/networks/{chain.geckoterminal}/tokens/{contract_address.lower()}"

    last_error: Exception | None = None
    for attempt in range(_RETRY_ATTEMPTS):
        try:
            response = requests.get(url, timeout=_TIMEOUT_S)
        except _RETRYABLE_ERRORS as e:
            last_error = e
        else:
            if response.status_code in _ANSWERED:
                return response.json()
            last_error = requests.HTTPError(
                f"{response.status_code} for {url}", response=response
            )

        if attempt < _RETRY_ATTEMPTS - 1:
            delay = _RETRY_BACKOFF_BASE_S * (2 ** attempt)
            logger.warning("Token request failed (%s), retrying in %.0fs",
                           last_error, delay)
            time.sleep(delay)

    raise Unreachable(
        f"geckoterminal gave no answer for {contract_address} after "
        f"{_RETRY_ATTEMPTS} attempts"
    ) from last_error
