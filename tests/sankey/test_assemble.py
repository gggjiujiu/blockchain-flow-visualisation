from datetime import date
from fractions import Fraction

from backend.engine.edges import (
    BURN,
    MINT,
    STOP_BELOW_THRESHOLD,
    STOP_HIGH_TRAFFIC,
    STOP_HOP_LIMIT,
    Edge,
)
from backend.engine.inbound import STOP_MINT
from backend.sankey.assemble import (
    Link,
    LinkDetail,
    LinkOrigin,
    LinkStop,
    amount_text,
    assemble,
    origin_share,
    to_dict,
)
from backend.labels.services import Label, Labels
from backend.sankey.nodes import Node

from tests.conftest import NO_LABELS

DAY = date(2009, 1, 1)


def edge(src: str = "B", dst: str = "A", amount: int | Fraction = 10, hop: int = 1,
         event_id: str = "ev", via_tx: str = "dep", block_timestamp: int = 100,
         stop: str | None = None) -> Edge:
    return Edge(
        event_id=event_id, hop=hop, src=src, dst=dst, amount=Fraction(amount),
        via_tx=via_tx, partition_date=DAY, block_timestamp=block_timestamp, stop=stop,
    )


def test_one_edge_becomes_one_link_between_two_nodes():
    graph = assemble([edge()], NO_LABELS)

    assert set(graph.nodes) == {Node("0:A", "A", 0, "seed"), Node("1:B", "B", 1, "address")}
    assert graph.links == [Link(
        source="1:B", target="0:A", value="10", event_id="ev", hop=1, stops=[],
        details=[LinkDetail("dep", "10", 100)],
        origins=[LinkOrigin("1:B", "10")],
    )]


def test_same_payer_twice_in_one_event_merges_into_one_band():
    # B paid into two deposits that funded the same outflow, so one band
    # carries both and the deposits become its details
    edges = [
        edge(amount=1, via_tx="dep1", block_timestamp=100),
        edge(amount=23, via_tx="dep2", block_timestamp=200),
    ]
    graph = assemble(edges, NO_LABELS)

    assert graph.links == [Link(
        source="1:B", target="0:A", value="24", event_id="ev", hop=1, stops=[],
        details=[LinkDetail("dep2", "23", 200), LinkDetail("dep1", "1", 100)],
        origins=[LinkOrigin("1:B", "24")],
    )]


def test_different_events_stay_apart_between_the_same_pair():
    # the same two addresses, two causal chains: two bands, not one
    edges = [edge(amount=2, event_id="ev1"), edge(amount=4, event_id="ev2")]
    graph = assemble(edges, NO_LABELS)

    assert {(link.event_id, link.value) for link in graph.links} == {
        ("ev1", "2"), ("ev2", "4"),
    }


def test_a_followed_share_and_a_stopped_one_stay_apart():
    # one share was traced further, the other was too small to follow: one
    # band has a chain behind it and the other ends where it is
    edges = [
        edge(amount=9, via_tx="dep1"),
        edge(amount=1, via_tx="dep2", stop=STOP_BELOW_THRESHOLD),
    ]
    graph = assemble(edges, NO_LABELS)

    assert {(link.value, tuple(link.stops)) for link in graph.links} == {
        ("9", ()),
        ("1", (LinkStop(STOP_BELOW_THRESHOLD, "1", 1),)),
    }


def test_two_stop_reasons_merge_into_one_band():
    # nobody looked behind any of these three, so they make the same
    # picture and belong in one band; why each stopped is kept as a
    # breakdown rather than splitting it
    edges = [
        edge(amount=1, via_tx="dep1", stop=STOP_BELOW_THRESHOLD),
        edge(amount=8, via_tx="dep2", stop=STOP_HIGH_TRAFFIC),
        edge(amount=2, via_tx="dep3", stop=STOP_HIGH_TRAFFIC),
    ]
    graph = assemble(edges, NO_LABELS)

    assert len(graph.links) == 1
    assert graph.links[0].value == "11"
    assert graph.links[0].stops == [
        LinkStop(STOP_HIGH_TRAFFIC, "10", 2),
        LinkStop(STOP_BELOW_THRESHOLD, "1", 1),
    ]


def test_same_address_at_two_hops_is_two_nodes():
    # B pays the seed and also pays itself one hop further upstream
    edges = [edge(src="B", dst="A", hop=1), edge(src="B", dst="B", hop=2)]
    graph = assemble(edges, NO_LABELS)

    assert {node.id for node in graph.nodes} == {"0:A", "1:B", "2:B"}
    assert {(link.source, link.target) for link in graph.links} == {
        ("1:B", "0:A"), ("2:B", "1:B"),
    }


def test_mint_node_is_marked():
    graph = assemble([edge(src=MINT, hop=2, dst="B", stop=STOP_MINT)], NO_LABELS)

    assert {(node.id, node.kind) for node in graph.nodes} == {
        ("1:B", "address"), ("2:mint", "mint"),
    }


class Naming(Labels):
    """Labels one address and keeps every address it was asked about.

    Answers without any of the state the real one loads, so it does not
    build any."""

    def __init__(self, address: str, label: Label) -> None:
        self.address = address
        self.label = label
        self.asked: list[str] = []

    def get(self, address_sid):
        self.asked.append(address_sid)
        return self.label if address_sid == self.address else None

    def prefetch(self, address_sids):
        return None


def test_a_labelled_address_carries_its_label():
    labels = Naming("B", Label("DeepBit.net", ("miner", "service")))

    graph = assemble([edge(src="B", dst="A")], labels)

    named = {node.id: node.label for node in graph.nodes}
    assert named["1:B"] == Label("DeepBit.net", ("miner", "service"))
    assert named["0:A"] is None


def test_the_pictures_own_nodes_are_never_asked_about():
    # mint, burn and unrecorded are the picture's words for where money
    # came from or went, not addresses a label service could know.
    labels = Naming("nobody", Label("Somebody", ()))

    assemble([edge(src=MINT, hop=2, dst="B", stop=STOP_MINT)], labels)

    assert labels.asked == ["B"]


def test_burn_node_is_marked():
    # the outbound side's terminal: hop 0 means the seed spent it, and the
    # money left for good
    graph = assemble([edge(src="A", hop=0, dst=BURN, stop="burn")], NO_LABELS)

    assert {(node.id, node.kind) for node in graph.nodes} == {
        ("0:A", "seed"), ("-1:burn", "burn"),
    }


def test_a_band_carries_the_origins_behind_it():
    # X and Y funded B, B paid the seed: the seed's band is 80% X, 20% Y
    edges = [
        edge(src="B", dst="A", amount=10),
        edge(src="X", dst="B", amount=8, hop=2, stop=STOP_HOP_LIMIT),
        edge(src="Y", dst="B", amount=2, hop=2, stop=STOP_HOP_LIMIT),
    ]
    graph = assemble(edges, NO_LABELS)
    paid_to_seed = next(link for link in graph.links if link.target == "0:A")

    assert paid_to_seed.origins == [
        LinkOrigin("2:X", "8"), LinkOrigin("2:Y", "2"),
    ]


def test_the_blend_carries_into_every_band_an_address_pays():
    # B holds 80% X and 20% Y, and pays it out twice; each payment is the
    # same blend, since money has no markings
    edges = [
        edge(src="B", dst="A", amount=5, via_tx="dep1"),
        edge(src="B", dst="A", amount=5, via_tx="dep2", event_id="ev2"),
        edge(src="X", dst="B", amount=8, hop=2, stop=STOP_HOP_LIMIT),
        edge(src="Y", dst="B", amount=2, hop=2, stop=STOP_HOP_LIMIT),
        edge(src="X", dst="B", amount=8, hop=2, event_id="ev2", stop=STOP_HOP_LIMIT),
        edge(src="Y", dst="B", amount=2, hop=2, event_id="ev2", stop=STOP_HOP_LIMIT),
    ]
    graph = assemble(edges, NO_LABELS)
    paid_to_seed = [link for link in graph.links if link.target == "0:A"]

    for link in paid_to_seed:
        assert link.origins == [LinkOrigin("2:X", "4"), LinkOrigin("2:Y", "1")]


def test_an_origin_reaches_across_three_hops():
    edges = [
        edge(src="B", dst="A", amount=6),
        edge(src="C", dst="B", amount=6, hop=2),
        edge(src="D", dst="C", amount=6, hop=3, stop=STOP_HOP_LIMIT),
    ]
    graph = assemble(edges, NO_LABELS)
    paid_to_seed = next(link for link in graph.links if link.target == "0:A")

    assert paid_to_seed.origins == [LinkOrigin("3:D", "6")]


def test_events_do_not_borrow_each_other_s_origins():
    # the same pair of addresses in two events, funded from two places
    edges = [
        edge(src="B", dst="A", amount=4, event_id="ev1"),
        edge(src="B", dst="A", amount=6, event_id="ev2"),
        edge(src="X", dst="B", amount=4, hop=2, event_id="ev1", stop=STOP_HOP_LIMIT),
        edge(src="Y", dst="B", amount=6, hop=2, event_id="ev2", stop=STOP_HOP_LIMIT),
    ]
    graph = assemble(edges, NO_LABELS)
    by_event = {link.event_id: link for link in graph.links if link.target == "0:A"}

    assert by_event["ev1"].origins == [LinkOrigin("2:X", "4")]
    assert by_event["ev2"].origins == [LinkOrigin("2:Y", "6")]


def test_a_mint_is_an_origin():
    edges = [
        edge(src="B", dst="A", amount=50),
        edge(src=MINT, dst="B", amount=50, hop=2, stop=STOP_MINT),
    ]
    graph = assemble(edges, NO_LABELS)
    paid_to_seed = next(link for link in graph.links if link.target == "0:A")

    assert paid_to_seed.origins == [LinkOrigin("2:mint", "50")]


def test_a_stopped_share_starts_where_it_stopped():
    # B's 1 was too small to follow, so it starts at B; the 9 that was
    # followed comes from X
    edges = [
        edge(src="B", dst="A", amount=9, via_tx="dep1"),
        edge(src="B", dst="A", amount=1, via_tx="dep2", stop=STOP_BELOW_THRESHOLD),
        edge(src="X", dst="B", amount=9, hop=2, stop=STOP_HOP_LIMIT),
    ]
    graph = assemble(edges, NO_LABELS)
    to_seed = [link for link in graph.links if link.target == "0:A"]
    followed = next(link for link in to_seed if not link.stops)
    stopped = next(link for link in to_seed if link.stops)

    assert followed.origins == [LinkOrigin("2:X", "9")]
    assert stopped.origins == [LinkOrigin("1:B", "1")]


def test_origin_share_of_a_stopped_edge_is_its_own_payer():
    stopped = edge(amount=8, stop=STOP_HOP_LIMIT)

    assert origin_share(stopped, {"2:X": Fraction(8)}, "1:B") == {"1:B": Fraction(8)}


def test_origin_share_of_a_stopped_downstream_edge_keeps_the_blend():
    # downstream the stop is about the recipient, not the payer, so the
    # money keeps the colour it arrived in
    stopped = edge(src="A", dst="R", amount=8, hop=0, stop=STOP_HOP_LIMIT)

    assert origin_share(stopped, {"2:X": Fraction(8)}, "0:A") == {"2:X": Fraction(8)}


def test_an_origin_reaches_across_the_seed_into_the_outbound_side():
    # X funded A, who paid R: the band into R is X's money, not A's
    edges = [
        edge(src="X", dst="A", amount=6, hop=1, stop=STOP_HOP_LIMIT),
        edge(src="A", dst="R", amount=6, hop=0, via_tx="out", stop=STOP_HOP_LIMIT),
    ]
    graph = assemble(edges, NO_LABELS)
    outbound_link = next(link for link in graph.links if link.target == "-1:R")

    assert outbound_link.origins == [LinkOrigin("1:X", "6")]


def test_origin_share_with_nothing_upstream_is_its_own_payer():
    assert origin_share(edge(amount=5), {}, "1:B") == {"1:B": Fraction(5)}


def test_origin_share_scales_the_payer_s_blend_to_this_edge():
    upstream = {"2:X": Fraction(5), "2:Y": Fraction(3), "2:Z": Fraction(2)}

    assert origin_share(edge(amount=4), upstream, "1:B") == {
        "2:X": Fraction(2), "2:Y": Fraction(6, 5), "2:Z": Fraction(4, 5),
    }


def test_origin_share_stays_exact_when_the_split_does_not_divide():
    upstream = {"2:X": Fraction(2), "2:Y": Fraction(1)}
    share = origin_share(edge(amount=1), upstream, "1:B")

    assert share == {"2:X": Fraction(2, 3), "2:Y": Fraction(1, 3)}
    assert sum(share.values()) == 1


def test_fractional_amounts_keep_sub_unit_digits():
    graph = assemble([edge(amount=Fraction(23, 24))], NO_LABELS)

    assert graph.links[0].value == "0.958333"


def test_to_dict_is_json_shaped():
    graph = assemble([edge(stop=STOP_HOP_LIMIT)], NO_LABELS)
    data = to_dict(graph)

    assert {"id": "0:A", "address": "A", "hop": 0, "kind": "seed",
            "label": None} in data["nodes"]
    assert data["links"][0]["details"] == [
        {"via_tx": "dep", "amount": "10", "block_timestamp": 100},
    ]
    assert data["links"][0]["origins"] == [{"origin": "1:B", "amount": "10"}]
    assert data["links"][0]["stops"] == [
        {"reason": STOP_HOP_LIMIT, "amount": "10", "count": 1},
    ]


def test_empty_edge_list():
    graph = assemble([], NO_LABELS)

    assert (graph.nodes, graph.links) == ([], [])


def test_amount_text_keeps_a_whole_number_whole():
    assert amount_text(Fraction(60_000_000_000_000_000_000)) == "60000000000000000000"


def test_amount_text_cuts_rather_than_rounds():
    # 7/3 is 2.333...; the digits past the sixth go, they do not round up
    assert amount_text(Fraction(7, 3)) == "2.333333"
    assert amount_text(Fraction(1, 8)) == "0.125"


def test_amount_text_never_reports_a_positive_amount_as_nothing():
    # the front end divides by a band's own amount, so zero would break it
    assert amount_text(Fraction(1, 10**9)) == "0.000001"
    assert amount_text(Fraction(0)) == "0"
