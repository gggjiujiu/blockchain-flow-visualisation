import hashlib
import json

from backend.labels.stop_concepts import derive
from backend.labels.stop_concepts.lookup import is_stop_concept, stop_concepts


def committed():
    with open(derive._OUTPUT, encoding="utf-8") as f:
        return json.load(f)


def test_the_committed_rule_is_what_the_taxonomy_derives():
    assert committed() == derive.derive()


def test_the_taxonomy_is_the_copy_the_rule_was_derived_from():
    on_disk = hashlib.sha256(derive._TAXONOMY.read_bytes()).hexdigest()

    assert committed()["source"]["sha256"] == on_disk


def test_a_service_stops_a_trace():
    assert is_stop_concept("service")
    assert is_stop_concept("exchange")


def test_stopping_reaches_the_deepest_concepts():
    # Both sit three or four levels under `service`, and the deeper one is
    # indented differently in the taxonomy, so it is the one a hand-rolled
    # parser drops.
    assert is_stop_concept("escrow_wallet")
    assert is_stop_concept("defi_dex_pair")


def test_mixing_does_not_stop_a_trace():
    # A root of its own in the taxonomy, and not one of ours, so nothing
    # under it stops anything either.
    assert not is_stop_concept("mixing")
    assert not is_stop_concept("coinjoin")


def test_both_spellings_of_a_concept_stop_a_trace():
    assert is_stop_concept("defi_derivatives")
    assert is_stop_concept("defi_derivative")


def test_a_mining_pool_stops_on_being_a_service_not_on_mining():
    # DeepBit's best label carries `miner` and `service`. Mining is what a
    # user does, so `miner` alone would not stop anything.
    assert not is_stop_concept("miner")
    assert any(is_stop_concept(c) for c in ["miner", "service"])


def test_a_labelled_address_that_is_nobodys_service_keeps_going():
    # The Allinvain thief carries three labels, none of them a service.
    assert not is_stop_concept("unknown")
    assert not is_stop_concept("perpetrator")
    assert not is_stop_concept("scam")


def test_a_concept_nobody_has_heard_of_keeps_going():
    assert not is_stop_concept("")
    assert not is_stop_concept("nonsense")


def test_the_list_cannot_be_changed_by_a_caller():
    assert isinstance(stop_concepts(), frozenset)
