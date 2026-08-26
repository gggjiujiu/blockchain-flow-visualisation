"""Restores the original capitalisation of a Bitcoin address.

The ledger stores every address in lower case, but a base58 address is case
sensitive and a label lookup with the wrong case silently finds nothing.
WalletExplorer's firstbits endpoint gives the address back as it appears on
chain.
"""

import logging
import time

import requests

logger = logging.getLogger(__name__)

URL = "https://www.walletexplorer.com/api/1/firstbits"

# One request per address, against a free service, so a deliberate pause
# between them keeps a few hundred lookups from looking like an attack.
DELAY_S = 0.2

# The service documents no rate limit but reserves the right to add one,
# answering 429 and refusing further requests for a while. Its own advice
# is to wait longer each time.
_RATE_LIMITED = 429
_RETRY_ATTEMPTS = 4
_RETRY_BACKOFF_BASE_S = 5.0

_TIMEOUT_S = (10, 30)  # (connect, read). Without these a dead connection hangs forever

_RETRYABLE_ERRORS = (
    requests.ConnectionError,
    requests.Timeout,
    requests.exceptions.ChunkedEncodingError,
)

# Bech32 addresses are defined to be all one case and are written in lower
# case, so the ledger already holds them exactly as the world spells them.
# The prefix is the human readable part plus its separator; what follows is
# drawn from an alphabet that leaves out 1, b, i and o.
_BECH32_PREFIX = "bc1"
_BECH32_CHARS = frozenset("qpzry9x8gf2tvdw0s3jn54khce6mua7l")
_BECH32_MAX_LEN = 90  # the format's own ceiling
_BECH32_MIN_LEN = 14

# Upstream's own prefix, not an address. No service will know the string.
_NONSTANDARD_PREFIX = "nonstandard"

# How an address's capitalisation gets settled. Only FIRSTBITS costs a
# request; the other two are decided from the string itself.
SOURCE_FIRSTBITS = "firstbits"
SOURCE_BECH32 = "bech32"
SOURCE_NONSTANDARD = "nonstandard"


class Unreachable(RuntimeError):
    """Raised when the service will not answer, so a run can stop cleanly
    rather than keep pushing. Not an answer about the address."""


def _is_bech32(address: str) -> bool:
    """Whether this really is a bech32 address, not merely something that
    starts the same way."""
    if not address.startswith(_BECH32_PREFIX):
        return False
    if not _BECH32_MIN_LEN <= len(address) <= _BECH32_MAX_LEN:
        return False
    return set(address[len(_BECH32_PREFIX):]) <= _BECH32_CHARS


def classify(address: str) -> str:
    """Which of the three ways this address's capitalisation is settled.

    Answers before any request is made, so a caller can record how an
    answer was reached without inferring it afterwards.
    """
    if _is_bech32(address):
        return SOURCE_BECH32
    if _is_nonstandard(address):
        return SOURCE_NONSTANDARD
    return SOURCE_FIRSTBITS


def needs_restoring(address: str) -> bool:
    """Whether this address has to be looked up at all."""
    return classify(address) == SOURCE_FIRSTBITS


def _is_nonstandard(address: str) -> bool:
    return address.startswith(_NONSTANDARD_PREFIX)


def restore(address: str) -> str | None:
    """The address with its original capitalisation, or None if there is no
    such form to be had.

    Takes the lower-case form the ledger stores. Bech32 addresses come back
    unchanged without a request; a nonstandard identifier comes back as
    None, also without one. None is a definitive answer and worth caching;
    a service that will not answer raises Unreachable instead, so a caller
    never records a temporary failure as a permanent one.
    """
    source = classify(address)
    if source == SOURCE_BECH32:
        return address
    if source == SOURCE_NONSTANDARD:
        logger.debug("%s is not an address, nothing to restore", address)
        return None

    payload = _get(address)
    if not payload.get("found"):
        logger.debug("firstbits has no record of %s", address)
        return None

    restored = payload.get("address")
    if restored is None:
        logger.warning("firstbits said found but returned no address for %s", address)
        return None

    # The query parameter is a prefix, so guard against an answer about
    # some other address. Only the one asked about counts.
    if restored.lower() != address:
        logger.warning("firstbits answered %s for %s, ignoring", restored, address)
        return None

    return restored


def _get(address: str) -> dict:
    """The service's parsed answer, retrying while it refuses to give one.

    The query parameter is named prefix, but the whole address goes in it.
    """
    last_error: Exception | None = None
    for attempt in range(_RETRY_ATTEMPTS):
        time.sleep(DELAY_S)
        try:
            response = requests.get(
                URL, params={"prefix": address}, timeout=_TIMEOUT_S
            )
            if response.status_code == _RATE_LIMITED:
                delay = _RETRY_BACKOFF_BASE_S * (2 ** attempt)
                logger.warning("firstbits rate limited, waiting %.0fs", delay)
                time.sleep(delay)
                continue
            response.raise_for_status()
            return response.json()
        except _RETRYABLE_ERRORS as e:
            last_error = e
            delay = _RETRY_BACKOFF_BASE_S * (2 ** attempt)
            logger.warning("firstbits request failed (%s), retrying in %.0fs", e, delay)
            time.sleep(delay)

    raise Unreachable(
        f"firstbits gave no answer for {address} after {_RETRY_ATTEMPTS} attempts"
    ) from last_error
