"""Attribution methods: which of an address's deposits paid for a spend.

FIFO says the oldest went first, LIFO the newest, haircut says all of them
gave up a share. That choice is the only thing that varies between them;
the replay around it is the same either way, which is why it lives here on
its own.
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


def drain_haircut(queue: list[QueueLot], amount: int) -> list[AttributedSource]:
    """Take a share of every deposit, in proportion to what each has left.

    An exact share is almost never whole, so each lot takes the whole part
    and the units left over go to the largest fractions. The parts add up
    to amount exactly, and a lot never carries a fraction into the next
    outflow, where it would compound. A share that rounds to nothing is
    left out rather than reported as zero."""
    if amount <= 0:
        return []
    total = sum(lot.remaining for lot in queue)
    if total < amount:
        raise RuntimeError(
            f"queue holds {total} with {amount} to deduct, "
            f"replay_start must be wrong (balance went negative undetected)"
        )

    taken = [amount * lot.remaining // total for lot in queue]
    # Comparing the leftovers of that division ranks the fractions without
    # leaving whole numbers. Ties keep the queue's own order, since sorting
    # is stable, so the same passbook is always drained the same way.
    order = sorted(range(len(queue)),
                   key=lambda i: -(amount * queue[i].remaining % total))
    for i in order[:amount - sum(taken)]:
        taken[i] += 1

    breakdown: list[AttributedSource] = []
    for lot, take in zip(queue, taken):
        if take == 0:
            continue
        lot.remaining -= take
        breakdown.append(AttributedSource(
            lot.tx_sid, lot.partition_date, lot.block_number, lot.tx_index,
            lot.pair_index, lot.block_timestamp, take
        ))
    # Only a spend of the whole balance empties a lot here, but the queue
    # still has to hold none of them: what is left in it at the window's
    # end is drawn as residual deposits.
    queue[:] = [lot for lot in queue if lot.remaining > 0]
    return breakdown


_REGISTRY: dict[str, Drain] = {
    "fifo": drain_fifo,
    "lifo": drain_lifo,
    "haircut": drain_haircut,
}


def all_ids() -> list[str]:
    return sorted(_REGISTRY)


def get(method_id: str) -> Drain:
    drain = _REGISTRY.get(method_id)
    if drain is None:
        raise KeyError(f"unsupported method {method_id!r}; known: {sorted(_REGISTRY)}")
    return drain
