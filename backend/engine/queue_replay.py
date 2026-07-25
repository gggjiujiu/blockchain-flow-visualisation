"""FIFO queue replay: attribute outflows to the deposits that funded them.

- From replay_start onward: a deposit becomes a new lot at the back of the
  queue; an outflow is deducted from the front (oldest first), draining
  lots fully or partially as needed.
- A lot remembers which transaction it came from, and that transaction's
  partition_date, to later look up its counterparties.
- attribute_window explains every outflow inside a query window in one
  replay pass; attribute_outflow explains a single outflow (used by the
  recursive hop and the CLI).
"""

import argparse
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from backend import db
from backend.engine.balance import find_replay_start, running_balance
from backend.engine.datasource import PassbookEntry, fetch_passbook, fetch_passbook_until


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


def _drain_fifo(queue: list[QueueLot], amount: int) -> list[AttributedSource]:
    """Deduct amount from the front of the queue, removing drained lots.
    Returns which lots were taken from and how much from each."""
    breakdown: list[AttributedSource] = []
    remaining = amount
    while remaining > 0:
        if not queue:
            raise RuntimeError(
                f"queue empty with {remaining} left to deduct, "
                f"replay_start must be wrong (balance went negative undetected)"
            )
        lot = queue[0]
        taken = min(lot.remaining, remaining)
        lot.remaining -= taken
        remaining -= taken
        breakdown.append(AttributedSource(
            lot.tx_sid, lot.partition_date, lot.block_number, lot.tx_index, taken
        ))
        if lot.remaining == 0:
            queue.pop(0)
    return breakdown


def attribute_window(
    entries: list[PassbookEntry], replay_start: int, window_start_ts: int
) -> list[tuple[PassbookEntry, list[AttributedSource]]]:
    """Explain every outflow inside the query window in one replay pass.

    Walks entries from replay_start to the end, maintaining the queue as
    usual; whenever an outflow drains the queue, the drained pieces are
    its funding breakdown. Outflows before window_start_ts drain silently
    (their money is gone either way); outflows at or after it are
    reported, in passbook order.

    entries must already stop at the window end (fetch_passbook's
    before_ts does this), so only the window start is needed here."""
    queue: list[QueueLot] = []
    results: list[tuple[PassbookEntry, list[AttributedSource]]] = []
    for entry in entries[replay_start:]:
        if entry.net > 0:
            queue.append(QueueLot(
                entry.tx_sid, entry.partition_date,
                entry.block_number, entry.tx_index, entry.net,
            ))
        elif entry.net < 0:
            breakdown = _drain_fifo(queue, -entry.net)
            if entry.block_timestamp >= window_start_ts:
                results.append((entry, breakdown))
    return results


def attribute_outflow(
    entries: list[PassbookEntry], replay_start: int, target_index: int
) -> list[AttributedSource]:
    """FIFO-attribute the outflow at target_index to its funding deposits.
    The returned amounts add up to exactly the outflow, no more and no less."""
    target = entries[target_index]
    if target.net >= 0:
        raise ValueError(f"entry {target_index} is not an outflow (net={target.net})")

    queue = replay_fifo(entries, replay_start, target_index)
    return _drain_fifo(queue, -target.net)


def _print_breakdown(breakdown: list[AttributedSource]) -> None:
    for source in breakdown:
        print(f"  {source.amount:>16}  <- {source.tx_sid} "
              f"(block {source.block_number}/{source.tx_index}, {source.partition_date})")


def main() -> None:
    """Usage:
      python -m backend.engine.queue_replay ADDR --at 825310 0
          single-outflow mode: attribute the outflow at (block 825310,
          tx_index 0); both numbers are in the passbook printout
      python -m backend.engine.queue_replay ADDR --window-start 2009-01-10 --window-end 2009-01-20
          window mode: attribute every outflow inside the window
          (--window-end optional, defaults to the end of the data)
    """
    parser = argparse.ArgumentParser(
        description="FIFO-attribute outflows to their funding deposits: "
                    "one entry (--at) or a whole window (--window-start)"
    )
    parser.add_argument("address", help="address_sid as stored in the ledger")
    parser.add_argument("--at", nargs=2, type=int, default=None,
                        metavar=("BLOCK", "TX_INDEX"),
                        help="single-outflow mode: the outflow entry's position")
    parser.add_argument("--window-start", type=date.fromisoformat, default=None,
                        help="window mode: window start date (UTC)")
    parser.add_argument("--window-end", type=date.fromisoformat, default=None,
                        help="window mode: window end date (UTC, inclusive)")
    parser.add_argument("--token", default=None, help="token_sid filter (multi-token chains)")
    args = parser.parse_args()

    if (args.at is None) == (args.window_start is None):
        parser.error("give exactly one of --at or --window-start")
    if args.window_end is not None and args.window_start is None:
        parser.error("--window-end only makes sense with --window-start")

    def midnight_utc(d: date) -> int:
        return int(datetime.combine(d, datetime.min.time(), tzinfo=timezone.utc).timestamp())

    if args.at is not None:
        until_block, until_tx_index = args.at
        with db.connect(read_only=True) as conn:
            entries = fetch_passbook_until(
                conn, args.address, until_block, until_tx_index, args.token
            )
        if not entries:
            raise SystemExit(f"no entry at or before block {until_block}/{until_tx_index}")
        target_index = len(entries) - 1
        target = entries[target_index]
        if (target.block_number, target.tx_index) != (until_block, until_tx_index):
            raise SystemExit(
                f"no entry exactly at block {until_block}/{until_tx_index}; "
                f"closest earlier one is block {target.block_number}/{target.tx_index}"
            )

        balances = running_balance(args.address, entries)
        replay_start = find_replay_start(entries[:target_index], balances[:target_index])
        breakdown = attribute_outflow(entries, replay_start, target_index)

        print(f"Outflow at block {until_block}/{until_tx_index}: "
              f"{target.net} (tx {target.tx_sid})")
        print(f"Replay start: entry {replay_start}")
        _print_breakdown(breakdown)
        return

    window_start_ts = midnight_utc(args.window_start)
    before_ts = (midnight_utc(args.window_end + timedelta(days=1))
                 if args.window_end is not None else None)

    with db.connect(read_only=True) as conn:
        entries = fetch_passbook(conn, args.address, args.token, before_ts)
    balances = running_balance(args.address, entries)
    replay_start = find_replay_start(entries, balances, window_start_ts)

    results = attribute_window(entries, replay_start, window_start_ts)
    print(f"Replay start: entry {replay_start}")
    print(f"Outflows in window: {len(results)}")
    for entry, breakdown in results:
        day = datetime.fromtimestamp(entry.block_timestamp, tz=timezone.utc).date()
        print(f"{day.isoformat()} {entry.net} (tx {entry.tx_sid}, "
              f"block {entry.block_number}/{entry.tx_index})")
        _print_breakdown(breakdown)


if __name__ == "__main__":
    main()
