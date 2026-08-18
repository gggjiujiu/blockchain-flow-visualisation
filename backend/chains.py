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
    unit_scale: int  # smallest units in one coin: 1 BTC is 100_000_000 satoshi.
    netted: bool     # whether a ledger row is a whole transaction's net amount
                     # (Bitcoin) or one single transfer (Ethereum)

    @property
    def ledger_table(self) -> str:
        """Where this chain's passbook lives: one table per chain, each in a
        schema named after the chain."""
        return f"{self.id}.ledger"

    def address_sid(self, address: str) -> str:
        """Turn a plain address into the form the data uses: all lower
        case, with this chain's prefix in front.

        The data stores every address in lower case, but a Bitcoin address
        is case sensitive, so it has to be lowered to match."""
        return f"{self.sid_prefix}_{address.lower()}"


_REGISTRY: dict[str, ChainInfo] = {
    "ethereum": ChainInfo(id="ethereum", ledger_sid="ethereum-mainnet",
                          sid_prefix="1", unit_scale=10**18, netted=False),
    "bitcoin": ChainInfo(id="bitcoin", ledger_sid="bitcoin-mainnet",
                         sid_prefix="0", unit_scale=10**8, netted=True),
}


def all_ids() -> list[str]:
    return sorted(_REGISTRY)


def get(chain_id: str) -> ChainInfo:
    info = _REGISTRY.get(chain_id)
    if info is None:
        raise KeyError(f"unsupported chain {chain_id!r}; known: {sorted(_REGISTRY)}")
    return info
