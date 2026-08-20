"""The nodes of the picture: one address at one hop.

The same address two hops further upstream is a separate node, so its id
carries the hop as well.
"""

from dataclasses import dataclass

from backend.engine.edges import BURN, MINT, UNRECORDED

SEED_HOP = 0


@dataclass(frozen=True)
class Node:
    """One address at one hop. kind tells the front end what it is
    drawing: the seed the query is about, a mint where new money enters
    the picture, a burn where it leaves for good, an unrecorded source
    where money appears that the data never shows arriving, or an ordinary
    address."""
    id: str
    address: str
    hop: int
    kind: str


def node_id(hop: int, address: str) -> str:
    return f"{hop}:{address}"


def node_of(hop: int, address: str) -> Node:
    return Node(node_id(hop, address), address, hop, _kind(hop, address))


def _kind(hop: int, address: str) -> str:
    if address in (MINT, BURN, UNRECORDED):
        return address
    return "seed" if hop == SEED_HOP else "address"
