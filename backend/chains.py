"""Chain registry: static facts about each supported chain, collected in one place.

To add a chain, append a ChainInfo entry to _REGISTRY.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Unit:
    """The unit a query's amounts are in. Both fields are None when the
    token is unknown, which is every ERC-20 for now: the upstream registry
    ships those columns empty."""
    decimals: int | None
    symbol: str | None

    @property
    def scale(self) -> int:
        """How many smallest units make one whole one. 1 for an unknown
        token, whose amounts are already in smallest units."""
        return 1 if self.decimals is None else 10 ** self.decimals


@dataclass(frozen=True)
class ChainInfo:
    id: str          # upstream path segment, e.g. "ethereum"
    ledger_sid: str  # SID namespace used in the data, e.g. "ethereum-mainnet"
    sid_prefix: str  # address/tx SID prefix (tx_sid = "<sid_prefix>_<tx_hash>");
                     # note token SIDs use ledger_sid as prefix instead
    decimals: int    # how far the native coin divides: 1 BTC is 10**8 satoshi
    symbol: str      # what the native coin is called
    netted: bool     # whether a ledger row is a whole transaction's net amount
                     # (Bitcoin) or one single transfer (Ethereum)
    graphsense: str  # currency code in GraphSense URLs, e.g. "btc"
    case_sensitive_addresses: bool  # whether the original capitalisation has to
                     # be restored before a label lookup will match
    geckoterminal: str | None  # network code in GeckoTerminal URLs, e.g. "eth";
                     # None where token metadata is never looked up (Bitcoin
                     # has no contract tokens)
    token_required: bool  # whether a query must name a token; true for
                     # Ethereum, whose native coin this project does not trace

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

    def plain_address(self, address_sid: str) -> str:
        """The other way round: the address a sid names, prefix dropped.

        Only the prefix goes; the capitalisation the data lost is not
        something this can give back."""
        _, _, address = address_sid.partition("_")
        return address

    def token_sid(self, address: str) -> str:
        """Turn a token's contract address into the form the data uses: all
        lower case, with ledger_sid in front.

        Note the prefix is ledger_sid, not the sid_prefix an address gets."""
        return f"{self.ledger_sid}_{address.lower()}"


_REGISTRY: dict[str, ChainInfo] = {
    "ethereum": ChainInfo(id="ethereum", ledger_sid="ethereum-mainnet",
                          sid_prefix="1", decimals=18, symbol="ETH",
                          netted=False, graphsense="eth",
                          case_sensitive_addresses=False,
                          geckoterminal="eth", token_required=True),
    "bitcoin": ChainInfo(id="bitcoin", ledger_sid="bitcoin-mainnet",
                         sid_prefix="0", decimals=8, symbol="BTC",
                         netted=True, graphsense="btc",
                         case_sensitive_addresses=True,
                         geckoterminal=None, token_required=False),
}


def all_ids() -> list[str]:
    return sorted(_REGISTRY)


def get(chain_id: str) -> ChainInfo:
    info = _REGISTRY.get(chain_id)
    if info is None:
        raise KeyError(f"unsupported chain {chain_id!r}; known: {sorted(_REGISTRY)}")
    return info
