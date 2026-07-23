"""FIFO queue replay: attribute an outflow to the deposits that funded it.

- From replay_start onward: a deposit becomes a new lot at the back of the
  queue; an outflow is deducted from the front (oldest first), draining
  lots fully or partially as needed.
- A lot remembers which transaction it came from, and that transaction's
  partition_date, to later look up its counterparties.
"""

import argparse
from dataclasses import dataclass
from datetime import date

from backend import chains, db
from backend.engine.balance import find_replay_start, running_balance
from backend.engine.datasource import PassbookEntry, fetch_passbook


@dataclass
class QueueLot:
    """A deposit still (partly) unspent, sitting in the queue. Carries its
    own (block_number, tx_index) — the same values every participant's
    ledger row for that transaction shares — so a later recursive hop can
    look up a payer's own passbook position without re-querying for it."""
    tx_sid: str
    partition_date: date
    block_number: int
    tx_index: int
    remaining: int


@dataclass(frozen=True)
class AttributedSource:
    """One deposit (or part of it) that funded an outflow."""
    tx_sid: str
    partition_date: date
    block_number: int
    tx_index: int
    amount: int


def replay_fifo(
    entries: list[PassbookEntry], replay_start: int, target_index: int
) -> list[QueueLot]:
    """Replay deposits/outflows from replay_start up to (not including)
    target_index, then return the queue state right before target_index
    is applied. This is the set of lots available to fund it."""
    if not (replay_start <= target_index < len(entries)):
        raise ValueError(
            f"target_index {target_index} must be in [{replay_start}, {len(entries)})"
        )

    queue: list[QueueLot] = []
    for entry in entries[replay_start:target_index]:
        if entry.net > 0:
            queue.append(QueueLot(
                entry.tx_sid, entry.partition_date,
                entry.block_number, entry.tx_index, entry.net,
            ))
        else:
            _drain_fifo(queue, -entry.net)
    return queue


def _drain_fifo(queue: list[QueueLot], amount: int) -> None:
    """Deduct amount from the front of the queue, removing drained lots."""
    remaining = amount
    while remaining > 0:
        if not queue:
            raise RuntimeError(
                f"queue empty with {remaining} left to deduct — "
                f"replay_start must be wrong (balance went negative undetected)"
            )
        lot = queue[0]
        taken = min(lot.remaining, remaining)
        lot.remaining -= taken
        remaining -= taken
        if lot.remaining == 0:
            queue.pop(0)


def attribute_outflow(
    entries: list[PassbookEntry], replay_start: int, target_index: int
) -> list[AttributedSource]:
    """FIFO-attribute the outflow at target_index to its funding deposits.
    The returned amounts add up to exactly the outflow, no more and no less."""
    target = entries[target_index]
    if target.net >= 0:
        raise ValueError(f"entry {target_index} is not an outflow (net={target.net})")
    outflow = -target.net

    queue = replay_fifo(entries, replay_start, target_index)
    breakdown: list[AttributedSource] = []
    remaining = outflow
    for lot in queue:
        if remaining == 0:
            break
        taken = min(lot.remaining, remaining)
        breakdown.append(AttributedSource(
            lot.tx_sid, lot.partition_date, lot.block_number, lot.tx_index, taken
        ))
        remaining -= taken

    if remaining > 0:
        raise RuntimeError(
            f"queue only covers {outflow - remaining} of {outflow} — "
            f"replay_start must be wrong (balance went negative undetected)"
        )
    return breakdown


def main() -> None:
    parser = argparse.ArgumentParser(
        description="FIFO-attribute one outflow entry to its funding deposits"
    )
    parser.add_argument("chain", help="chain id, e.g. bitcoin")
    parser.add_argument("address", help="address_sid as stored in the ledger")
    parser.add_argument("entry_index", type=int, help="index of the outflow entry (see balance.py output)")
    parser.add_argument("--token", default=None, help="token_sid filter (multi-token chains)")
    args = parser.parse_args()

    chain = chains.get(args.chain)
    with db.connect(read_only=True) as conn:
        entries = fetch_passbook(conn, chain, args.address, args.token)
    balances = running_balance(args.address, entries)
    replay_start = find_replay_start(
        entries[:args.entry_index], balances[:args.entry_index]
    )

    target = entries[args.entry_index]
    breakdown = attribute_outflow(entries, replay_start, args.entry_index)

    print(f"Outflow at entry {args.entry_index}: {target.net} (tx {target.tx_sid})")
    print(f"Replay start: entry {replay_start}")
    for source in breakdown:
        print(f"  {source.amount:>16}  <- {source.tx_sid} "
              f"(block {source.block_number}/{source.tx_index}, {source.partition_date})")


if __name__ == "__main__":
    main()
