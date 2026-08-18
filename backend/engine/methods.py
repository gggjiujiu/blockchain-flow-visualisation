"""Attribution methods: which of an address's deposits paid for a spend.

FIFO says the oldest went first, LIFO the newest. That choice is the only
thing that varies between them; the replay around it is the same either
way, which is why it lives here on its own.
"""

from backend.engine.queue_replay import AttributedSource, Drain, QueueLot


def drain_fifo(queue: list[QueueLot], amount: int) -> list[AttributedSource]:
    """Spend the oldest deposit first."""
    return _take_from_one_end(queue, amount, 0)


def drain_lifo(queue: list[QueueLot], amount: int) -> list[AttributedSource]:
    """Spend the newest deposit first."""
    return _take_from_one_end(queue, amount, -1)


def _take_from_one_end(
    queue: list[QueueLot], amount: int, end: int
) -> list[AttributedSource]:
    """Deduct amount from one end of the queue, dropping lots as they run
    out. FIFO and LIFO differ by nothing but which end that is."""
    breakdown: list[AttributedSource] = []
    remaining = amount
    while remaining > 0:
        if not queue:
            raise RuntimeError(
                f"queue empty with {remaining} left to deduct, "
                f"replay_start must be wrong (balance went negative undetected)"
            )
        lot = queue[end]
        taken = min(lot.remaining, remaining)
        lot.remaining -= taken
        remaining -= taken
        breakdown.append(AttributedSource(
            lot.tx_sid, lot.partition_date, lot.block_number, lot.tx_index,
            lot.pair_index, lot.block_timestamp, taken
        ))
        if lot.remaining == 0:
            queue.pop(end)
    return breakdown


_REGISTRY: dict[str, Drain] = {
    "fifo": drain_fifo,
    "lifo": drain_lifo,
}


def all_ids() -> list[str]:
    return sorted(_REGISTRY)


def get(method_id: str) -> Drain:
    drain = _REGISTRY.get(method_id)
    if drain is None:
        raise KeyError(f"unsupported method {method_id!r}; known: {sorted(_REGISTRY)}")
    return drain
