"""The nodes of the picture: one address at one hop.

The same address two hops further upstream is a separate node, so its id
carries the hop as well.
"""

from dataclasses import dataclass

from backend.engine.edges import BURN, MINT, UNRECORDED
from backend.labels.services import Label, Labels

SEED_HOP = 0

SEED = "seed"
ADDRESS = "address"


@dataclass(frozen=True)
class Node:
    """One address at one hop. kind tells the front end what it is
    drawing: the seed the query is about, a mint where new money enters
    the picture, a burn where it leaves for good, an unrecorded source
    where money appears that the data never shows arriving, or an ordinary
    address. label is what the address is known as, None when nothing is
    known about it or there is nothing to know."""
    id: str
    address: str
    hop: int
    kind: str
    label: Label | None = None


def node_id(hop: int, address: str) -> str:
    return f"{hop}:{address}"


def node_of(hop: int, address: str, labels: Labels) -> Node:
    """One node, named by whatever the label service knows it as.

    Only the kinds that are real addresses are asked about: the rest are
    the picture's own words for where money came from or went, and asking
    a label service about those would be asking about nothing."""
    kind = _kind(hop, address)
    label = labels.get(address) if kind in (SEED, ADDRESS) else None
    return Node(node_id(hop, address), address, hop, kind, label)


def _kind(hop: int, address: str) -> str:
    if address in (MINT, BURN, UNRECORDED):
        return address
    return SEED if hop == SEED_HOP else ADDRESS
