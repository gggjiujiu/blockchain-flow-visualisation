"""Chain registry: static facts about each supported chain, collected in one place.

To add a chain, append a ChainInfo entry to _REGISTRY.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ChainInfo:
    id: str          # upstream path segment, e.g. "ethereum"
    ledger_sid: str  # SID namespace used in the data, e.g. "ethereum-mainnet"
    sid_prefix: str  # address/tx SID prefix (tx_sid = "<sid_prefix>_<tx_hash>");
                     # note token SIDs use ledger_sid as prefix instead


_REGISTRY: dict[str, ChainInfo] = {
    "ethereum": ChainInfo(id="ethereum", ledger_sid="ethereum-mainnet", sid_prefix="1"),
    "bitcoin": ChainInfo(id="bitcoin", ledger_sid="bitcoin-mainnet", sid_prefix="0"),
}


def all_ids() -> list[str]:
    return sorted(_REGISTRY)


def get(chain_id: str) -> ChainInfo:
    info = _REGISTRY.get(chain_id)
    if info is None:
        raise KeyError(f"unsupported chain {chain_id!r}; known: {sorted(_REGISTRY)}")
    return info
