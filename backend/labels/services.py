"""What GraphSense says an address is, and whether that ends a trace.

Reads the chain's tags.jsonl and answers about one address at a time.
An address nobody has asked about yet is asked about here when a key is
configured, and the answer is cached, so the question is only ever paid
for once.

Tracing and drawing both come through here: tracing needs to know whether
an address ends the chain, and the picture needs the name to show. Both
are read off the same record, since an address can be labelled without
being a service, and then it has a name but does not stop anything.
"""

import logging
from dataclasses import dataclass

from backend.chains import ChainInfo
from backend.config import GRAPHSENSE_API_KEY
from backend.labels import cache, firstbits, graphsense
from backend.labels.stop_concepts.lookup import is_stop_concept

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Label:
    """What one address is called and what kind of thing it is."""
    name: str
    concepts: tuple[str, ...]

    @property
    def stops(self) -> bool:
        """Whether an address carrying this label ends the trace."""
        return any(is_stop_concept(concept) for concept in self.concepts)


def from_response(response: dict) -> Label | None:
    """The label in one tag summary, or None when the address has none.

    best_label is a plain string and the display spelling of the label,
    while label_summary is keyed by a normalised form of it, so the
    matching summary is found by its own label field rather than by key.
    A best label with no summary leaves the concepts unknown, which is an
    address that can be named but cannot be judged.
    """
    name = response.get("best_label")
    if not name:
        return None
    for summary in response.get("label_summary", {}).values():
        if summary.get("label") == name:
            return Label(name, tuple(summary.get("concepts", ())))
    logger.warning("%r has no summary of its own, so its concepts are unknown", name)
    return Label(name, ())


class Labels:
    """The labels of one chain's addresses, cached on disk and in memory.

    Without a key nothing is ever asked, and an address missing from the
    cache reads as unlabelled. Tracing then runs further than it would
    have, which is the safer way to be wrong: stopping somewhere that is
    not a service would cut the picture short with nothing to show for it.
    """

    def __init__(self, chain: ChainInfo, online: bool | None = None) -> None:
        self._chain = chain
        self._tags_path = cache.tags_path(chain)
        self._tags = cache.load(self._tags_path)
        self._restored_path = cache.restored_path(chain)
        self._restored = (
            cache.load(self._restored_path) if chain.case_sensitive_addresses else {}
        )
        self._online = GRAPHSENSE_API_KEY is not None if online is None else online
        self._budget = graphsense.RequestBudget()

    def get(self, address_sid: str) -> Label | None:
        """What this address is, None when nothing is known about it."""
        address = self._chain.plain_address(address_sid)
        label = self._logged(address, self._tags.get(address), "cache")
        if address in self._tags or not self._online:
            return label

        self.prefetch([address_sid])
        return self._logged(address, self._tags.get(address), "GraphSense")

    def _logged(self, address: str, record: dict | None, source: str) -> Label | None:
        label = from_response(record["response"]) if record else None
        if label is None:
            logger.info("No label for %s from %s: not found", address, source)
        else:
            logger.info("Label for %s from %s: %s", address, source, label.name)
        return label

    def prefetch(self, address_sids: list[str]) -> None:
        """Ask about every one of these not asked about before, together.

        Whoever is about to want labels for a whole hop can say so here
        and pay for one request instead of one per address. Doing nothing
        is always a valid outcome: a failed lookup leaves the addresses
        unlabelled rather than ending the query.
        """
        if not self._online:
            return
        forms = self._to_ask(address_sids)
        if not forms:
            return
        try:
            summaries = graphsense.fetch_tag_summaries(
                self._chain, forms, self._budget
            )
        except RuntimeError as e:
            logger.warning("Asking about %d addresses failed (%s), "
                           "carrying on without their labels", len(forms), e)
            return
        self._record(summaries)

    def _to_ask(self, address_sids: list[str]) -> list[str]:
        """The spellings to ask the service with, for the addresses not
        asked about before."""
        forms = []
        seen = set()
        for address_sid in address_sids:
            address = self._chain.plain_address(address_sid)
            if address in self._tags or address in seen:
                continue
            seen.add(address)
            if not self._chain.case_sensitive_addresses:
                # The ledger's spelling is the one the service knows.
                forms.append(address)
                continue
            restored = self._restored_form(address)
            if restored is not None:
                forms.append(restored)
        return forms

    def _restored_form(self, address: str) -> str | None:
        """The original capitalisation of this address, None when there is
        none to be had.

        The ledger's lower-case spelling finds nothing at the service, so
        it has to be restored first, itself a lookup and itself cached.
        """
        kind = firstbits.classify(address)
        if kind == firstbits.SOURCE_NONSTANDARD:
            return None
        if kind == firstbits.SOURCE_BECH32:
            return address

        cached = self._restored.get(address)
        restored = self._logged_capitalisation(
            address, cached["restored"] if cached else None, "cache"
        )
        if cached is not None:
            return restored

        try:
            restored = firstbits.restore(address)
        except firstbits.Unreachable as e:
            # Temporary, so it is not written down as an answer.
            logger.warning("Cannot restore %s (%s)", address, e)
            return None
        record = cache.restored_record(address, restored)
        cache.append(self._restored_path, record)
        self._restored[address] = record
        return self._logged_capitalisation(address, restored, "firstbits")

    def _logged_capitalisation(
        self, address: str, restored: str | None, source: str
    ) -> str | None:
        if restored is None:
            logger.info("No capitalisation for %s from %s: not found", address, source)
        else:
            logger.info("Capitalisation for %s from %s: %s", address, source, restored)
        return restored

    def _record(self, summaries: list[dict]) -> None:
        """Keep what came back, under the spelling the ledger uses.

        Each answer names the address it answers, and lowering that is the
        ledger's spelling of it, since a restored address only ever
        differs from the ledger's by capitalisation. An answer that names
        nobody is dropped: there is no way to tell whose it is, and going
        by position would attach a label to the wrong address.
        """
        for summary in summaries:
            form = summary.get(graphsense.REQUEST_ADDRESS_FIELD)
            if form is None:
                logger.warning("Tag summary without %s, dropping it",
                               graphsense.REQUEST_ADDRESS_FIELD)
                continue
            address = form.lower()
            record = cache.tags_record(address, summary)
            cache.append(self._tags_path, record)
            self._tags[address] = record
