"""Turn an edge list into the nodes and links a Sankey draws.

- A node is one address at one hop, which pins it to one column. An edge
  runs from a payer to the address it paid, one hop closer to the seed,
  so a band always joins neighbouring columns.
- Edges of one event between the same two nodes become one band, their
  deposits kept as details. Edges of different events never merge: each
  is its own causal chain, and joining them would show money moving in a
  way it never did.
- Each band also carries where its money came from, which is what the
  front end colours it by. An origin is an address we stopped tracing at;
  everywhere else, what an address pays out is the same blend as what it
  took in.
- Amounts leave as plain satoshi numbers, since JSON has no form for the
  exact Fractions. Showing BTC is the front end's job.
"""

from collections.abc import Iterable
from dataclasses import asdict, dataclass
from fractions import Fraction

from backend.engine.edges import Edge
from backend.sankey.nodes import Node, node_id, node_of


@dataclass(frozen=True)
class LinkDetail:
    """One deposit inside a band, listed in its tooltip."""
    via_tx: str
    amount: float
    block_timestamp: int


@dataclass(frozen=True)
class LinkOrigin:
    """How much of a band started at one origin node."""
    origin: str
    amount: float


@dataclass(frozen=True)
class LinkStop:
    """One reason a band was not followed further: how much of it stopped
    for that reason, and how many expansions did not happen.

    That count can be larger than the number of deposits the band lists,
    since two expansions downstream can share one transaction."""
    reason: str
    amount: float
    count: int


@dataclass(frozen=True)
class Link:
    """One band, carrying value satoshi from source to target. value is
    the sum of its details, and of its origins, and of its stops when it
    has any. stops says why the band was not followed further, one entry
    per distinct reason, and is empty when it was followed."""
    source: str
    target: str
    value: float
    event_id: str
    hop: int
    stops: list[LinkStop]
    details: list[LinkDetail]
    origins: list[LinkOrigin]


@dataclass(frozen=True)
class GraphData:
    nodes: list[Node]
    links: list[Link]


def assemble(edges: list[Edge]) -> GraphData:
    """Turn an edge list into nodes and links.

    Edges become bands by event, endpoints and whether they were followed.
    Followed or not belongs in that key because it changes the picture: a
    followed band has more chain drawn behind it, and takes its colour
    from there. The reason it stopped does not belong, because two bands
    that both end where they are look alike. Those merge, and their
    reasons are listed on the band.

    One walk groups the bands, collects the nodes and works out each
    edge's origins. It runs from the furthest hop inwards, since an
    address's own funding must be known before what it passes on can be.

    Everything comes back sorted, so the same query is drawn the same way
    twice and two runs can be compared."""
    received: dict[tuple[str, int, str], dict[str, Fraction]] = {}
    origins: list[dict[str, Fraction]] = [{} for _ in edges]
    grouped: dict[tuple[str, str, str, bool], list[int]] = {}
    seen: dict[str, Node] = {}

    for index in sorted(range(len(edges)), key=lambda i: -edges[i].hop):
        edge = edges[index]
        source = node_id(edge.hop, edge.src)
        target = node_id(edge.hop - 1, edge.dst)

        followed = edge.stop is None
        grouped.setdefault((edge.event_id, source, target, followed), []).append(index)
        if source not in seen:
            seen[source] = node_of(edge.hop, edge.src)
        if target not in seen:
            seen[target] = node_of(edge.hop - 1, edge.dst)

        # share = {node_id: amount}    
        share = origin_share(edge, received.get((edge.event_id, edge.hop, edge.src), {}), source)
        origins[index] = share

        # Hand the blend on to whoever received it, for the next hop in.
        into = received.setdefault((edge.event_id, edge.hop - 1, edge.dst), {})
        for origin, amount in share.items():
            # into = {src_node_id: amount} (key of the into is (event_id, src_hop - 1, dst_addr).)
            into[origin] = into.get(origin, Fraction(0)) + amount

    links = [
        Link(
            source=source,
            target=target,
            value=float(sum(edges[i].amount for i in members)),
            event_id=event_id,
            hop=edges[members[0]].hop,
            stops=_merge_stops(edges[i] for i in members),
            details=sorted(
                (
                    LinkDetail(edges[i].via_tx, float(edges[i].amount), edges[i].block_timestamp)
                    for i in members
                ),
                key=lambda detail: (-detail.amount, detail.via_tx),
            ),
            origins=_merge_origins(origins[i] for i in members),
        )
        for (event_id, source, target, _followed), members in grouped.items()
    ]

    links.sort(key=lambda link: (-link.value, link.source, link.target,
                                 link.event_id, bool(link.stops)))
    # Furthest hop first, the order of the columns from the left.
    nodes = sorted(seen.values(), key=lambda node: (-node.hop, node.id))
    return GraphData(nodes=nodes, links=links)


def origin_share(
    edge: Edge, upstream: dict[str, Fraction], source: str
) -> dict[str, Fraction]:
    """Break one edge's money down by where it came from.

    A payer with nothing coming in is its own origin, and so is the payer
    of an edge stopped upstream, where the stop means nobody looked behind
    that payer. Otherwise the payer's blend is scaled to this edge's
    amount; either way the shares add up to edge.amount."""
    if not upstream or (edge.stop is not None and edge.hop > 0):
        return {source: edge.amount}
    total = sum(upstream.values())
    return {
        origin: edge.amount * amount / total
        for origin, amount in upstream.items()
    }


def _merge_stops(members: Iterable[Edge]) -> list[LinkStop]:
    """Add up why the edges behind one band were not followed, largest
    first so the reason most of the money stopped for shows up top.

    Comes back empty for a band that was followed, since a band is either
    all followed or all stopped: that is part of what grouped its edges."""
    merged: dict[str, tuple[Fraction, int]] = {}
    for edge in members:
        if edge.stop is None:
            continue
        amount, count = merged.get(edge.stop, (Fraction(0), 0))
        merged[edge.stop] = (amount + edge.amount, count + 1)
    return [
        LinkStop(reason, float(amount), count)
        for reason, (amount, count) in sorted(
            merged.items(), key=lambda item: (-item[1][0], item[0])
        )
    ]


def _merge_origins(shares: Iterable[dict[str, Fraction]]) -> list[LinkOrigin]:
    """Add up the origins of the edges behind one band, largest first so
    the biggest source shows up top when the band is inspected."""
    merged: dict[str, Fraction] = {}
    for share in shares:
        for origin, amount in share.items():
            merged[origin] = merged.get(origin, Fraction(0)) + amount
    return [
        LinkOrigin(origin, float(amount))
        for origin, amount in sorted(merged.items(), key=lambda item: (-item[1], item[0]))
    ]


def to_dict(graph: GraphData) -> dict:
    """The graph as plain dicts, ready for json.dump."""
    return asdict(graph)
