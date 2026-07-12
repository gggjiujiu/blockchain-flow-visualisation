"""Chain registry: static facts about each supported chain, collected in one place.

To add a chain, append a ChainInfo entry to _REGISTRY.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ChainInfo:
    id: str          # upstream path segment, e.g. "ethereum"
    ledger_sid: str  # SID namespace used in the data, e.g. "ethereum-mainnet"


_REGISTRY: dict[str, ChainInfo] = {
    "ethereum": ChainInfo(id="ethereum", ledger_sid="ethereum-mainnet"),
    "bitcoin": ChainInfo(id="bitcoin", ledger_sid="bitcoin-mainnet"),
}


def get(chain_id: str) -> ChainInfo:
    info = _REGISTRY.get(chain_id)
    if info is None:
        raise KeyError(f"unsupported chain {chain_id!r}; known: {sorted(_REGISTRY)}")
    return info
