"""What decimals and symbol a token has, read from GeckoTerminal.

Reads the chain's tokens.jsonl and answers about one contract at a time.
A token nobody has asked about yet is asked about here when fetching is
turned on, and the answer is cached, so the question is only ever paid
for once. Unknown collapses "never asked" and "asked, no such token" into
the same answer: the front end shows amounts in smallest units either way,
so nothing downstream needs to tell the two apart.
"""

import logging

from backend.chains import ChainInfo, Unit
from backend.config import COINGECKO_FETCH
from backend.tokens import cache, coingecko

logger = logging.getLogger(__name__)


def from_response(response: dict) -> Unit | None:
    """The unit in one token response, or None when the token is unknown.

    A definitive answer either carries attributes or says the token was
    not found; anything else read off it is treated the same as not found
    rather than raised, since a changed response shape should degrade the
    display, not the query.
    """
    attributes = response.get("data", {}).get("attributes")
    if not attributes:
        return None
    decimals, symbol = attributes.get("decimals"), attributes.get("symbol")
    if decimals is None or not symbol:
        return None
    return Unit(decimals, symbol)


def unit_for(chain: ChainInfo, token_sid: str | None) -> Unit:
    """The unit a query reports amounts in.

    Naming no token means the chain's own coin."""
    if token_sid is None:
        return Unit(chain.decimals, chain.symbol)
    if chain.geckoterminal is None:
        # No chain that reaches here should ever name a token: Bitcoin has
        # none. Caught rather than sent on to build a nonsense URL.
        logger.warning("%s has no token metadata source, treating %s as unknown",
                       chain.id, token_sid)
        return Unit(None, None)

    address = chain.plain_address(token_sid)
    path = cache.tokens_path(chain)
    records = cache.load(path)

    unit = _logged(address, records.get(address), "cache")
    if address in records or not COINGECKO_FETCH:
        return unit if unit is not None else Unit(None, None)

    try:
        response = coingecko.fetch_token_info(chain, address)
    except coingecko.Unreachable as e:
        logger.warning("Asking about %s failed (%s), showing smallest units",
                       address, e)
        return Unit(None, None)

    record = cache.token_record(address, response)
    cache.append(path, record)
    unit = _logged(address, record, "CoinGecko")
    return unit if unit is not None else Unit(None, None)


def _logged(address: str, record: dict | None, source: str) -> Unit | None:
    unit = from_response(record["response"]) if record else None
    if unit is None:
        logger.info("No token metadata for %s from %s: not found", address, source)
    else:
        logger.info("Token metadata for %s from %s: %s, %d decimals",
                    address, source, unit.symbol, unit.decimals)
    return unit
