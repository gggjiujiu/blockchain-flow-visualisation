import json

import pytest

from backend import chains
from backend.labels import cache, firstbits, graphsense
from backend.labels.services import Label, Labels, from_response

BITCOIN = chains.get("bitcoin")
ETHEREUM = chains.get("ethereum")

DEEPBIT = "1vaynert3x1kzbpzmgt2qdqrathirovi8"
RESTORED_DEEPBIT = "1VayNert3x1KzbpzMGt2qdqrAThiRovi8"
THIEF = "1kptdmb6p7h3ycwsyfqremkgmshqe1q3jg"


def summary(address: str, best: str | None = None, labels: dict | None = None) -> dict:
    """One address's tag summary, shaped as the service returns it."""
    answer = {
        graphsense.REQUEST_ADDRESS_FIELD: address,
        "tag_count": len(labels or {}),
        "label_summary": labels or {},
    }
    if best is not None:
        answer["best_label"] = best
    return answer


def labelled(name: str, *concepts: str) -> dict:
    """One entry of label_summary, keyed the way the service keys it."""
    return {name.lower().replace(".", " "): {"label": name, "concepts": list(concepts)}}


DEEPBIT_ANSWER = summary(RESTORED_DEEPBIT, "DeepBit.net",
                         labelled("DeepBit.net", "miner", "service"))
THIEF_ANSWER = summary(THIEF, "aaronbarr", labelled("aaronbarr", "unknown"))
NOTHING_ANSWER = summary("1nobody")


# from_response


def test_a_service_reads_back_with_its_name_and_concepts():
    assert from_response(DEEPBIT_ANSWER) == Label("DeepBit.net", ("miner", "service"))


def test_an_address_with_no_tags_has_no_label():
    assert from_response(NOTHING_ANSWER) is None


def test_a_best_label_with_no_summary_of_its_own_keeps_its_name():
    # Its concepts cannot be read, so it can be named but not judged.
    answer = summary("1odd", "Ghost", labelled("Somebody Else", "exchange"))

    assert from_response(answer) == Label("Ghost", ())


def test_the_summary_is_found_by_its_label_not_by_its_key():
    # best_label is the display spelling; the key is a normalised form.
    assert from_response(DEEPBIT_ANSWER) == Label("DeepBit.net", ("miner", "service"))


# Label.stops


def test_a_service_stops_a_trace():
    assert Label("DeepBit.net", ("miner", "service")).stops


def test_a_concept_deep_under_service_stops_a_trace():
    assert Label("Somebody", ("escrow_wallet",)).stops


def test_mixing_does_not_stop_a_trace():
    assert not Label("Somebody", ("coinjoin",)).stops


def test_a_label_that_is_nobodys_service_does_not_stop():
    assert not Label("aaronbarr", ("unknown",)).stops
    assert not Label("Somebody", ()).stops


# Labels, reading the cache


@pytest.fixture
def label_dir(tmp_path, monkeypatch):
    """Point the label cache at an empty directory of this test's own."""
    monkeypatch.setattr(cache, "LABELS_DIR", tmp_path)
    return tmp_path


def write_tags(chain, *records: dict) -> None:
    for record in records:
        cache.append(cache.tags_path(chain), record)


def test_an_address_in_the_cache_reads_back(label_dir):
    write_tags(BITCOIN, cache.tags_record(DEEPBIT, DEEPBIT_ANSWER))

    labels = Labels(BITCOIN, online=False)

    assert labels.get(BITCOIN.address_sid(DEEPBIT)) == Label(
        "DeepBit.net", ("miner", "service")
    )


def test_an_address_the_cache_has_never_heard_of_is_unlabelled(label_dir):
    labels = Labels(BITCOIN, online=False)

    assert labels.get(BITCOIN.address_sid("1stranger")) is None


def test_nothing_is_written_when_there_is_no_asking(label_dir):
    labels = Labels(BITCOIN, online=False)

    labels.get(BITCOIN.address_sid("1stranger"))

    assert not cache.tags_path(BITCOIN).exists()


def test_a_sid_finds_the_record_the_plain_address_is_keyed_by(label_dir):
    write_tags(ETHEREUM, cache.tags_record("0xabc", summary(
        "0xabc", "Somebody", labelled("Somebody", "exchange"))))

    labels = Labels(ETHEREUM, online=False)

    assert labels.get("1_0xabc") is not None


# Labels, asking the service


class Recorder:
    """Stands in for the service, answering from a script and keeping
    every batch it was asked about."""

    def __init__(self) -> None:
        self.answers: list[dict] = []
        self.asked: list[list[str]] = []

    def __call__(self, chain, addresses, budget=None) -> list[dict]:
        self.asked.append(list(addresses))
        return self.answers


@pytest.fixture
def service(monkeypatch):
    """Answer label requests from a script instead of over the network."""
    recorder = Recorder()
    monkeypatch.setattr(graphsense, "fetch_tag_summaries", recorder)
    return recorder


@pytest.fixture
def no_restoring(monkeypatch):
    """Bitcoin's capitalisation, without the service that restores it."""
    monkeypatch.setattr(firstbits, "restore", lambda address: RESTORED_DEEPBIT)


def test_an_unknown_address_is_asked_about_and_kept(label_dir, service, no_restoring):
    service.answers = [DEEPBIT_ANSWER]

    label = Labels(BITCOIN, online=True).get(BITCOIN.address_sid(DEEPBIT))

    assert label == Label("DeepBit.net", ("miner", "service"))
    assert json.loads(cache.tags_path(BITCOIN).read_text())["address"] == DEEPBIT


def test_the_same_address_is_only_ever_asked_about_once(label_dir, service,
                                                        no_restoring):
    service.answers = [DEEPBIT_ANSWER]
    labels = Labels(BITCOIN, online=True)

    labels.get(BITCOIN.address_sid(DEEPBIT))
    labels.get(BITCOIN.address_sid(DEEPBIT))

    assert len(service.asked) == 1


def test_an_address_with_no_tags_is_not_asked_about_again(label_dir, service,
                                                          no_restoring):
    # The negative answer is an answer, and has to be kept as one.
    service.answers = [summary(RESTORED_DEEPBIT)]
    labels = Labels(BITCOIN, online=True)

    labels.get(BITCOIN.address_sid(DEEPBIT))
    labels.get(BITCOIN.address_sid(DEEPBIT))

    assert len(service.asked) == 1


def test_one_request_covers_a_whole_batch(label_dir, service, monkeypatch):
    monkeypatch.setattr(firstbits, "restore", lambda address: address.upper())

    Labels(BITCOIN, online=True).prefetch(
        [BITCOIN.address_sid(a) for a in ("1aaa", "1bbb", "1aaa")]
    )

    assert service.asked == [["1AAA", "1BBB"]]


def test_a_failed_request_leaves_the_address_unlabelled(label_dir, monkeypatch,
                                                        no_restoring):
    def refuse(chain, addresses, budget=None):
        raise RuntimeError("the service is down")

    monkeypatch.setattr(graphsense, "fetch_tag_summaries", refuse)

    assert Labels(BITCOIN, online=True).get(BITCOIN.address_sid(DEEPBIT)) is None


def test_bitcoin_is_asked_about_by_its_restored_capitalisation(label_dir, service,
                                                               no_restoring):
    service.answers = [DEEPBIT_ANSWER]

    Labels(BITCOIN, online=True).get(BITCOIN.address_sid(DEEPBIT))

    assert service.asked == [[RESTORED_DEEPBIT]]
    assert json.loads(cache.restored_path(BITCOIN).read_text())["restored"] == (
        RESTORED_DEEPBIT
    )


def test_ethereum_is_asked_about_as_the_ledger_spells_it(label_dir, service):
    Labels(ETHEREUM, online=True).get("1_0xabc")

    assert service.asked == [["0xabc"]]
