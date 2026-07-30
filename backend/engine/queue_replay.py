"""FIFO queue replay: attribute outflows to the deposits that funded them.

- From replay_start onward: a deposit becomes a new lot at the back of the
  queue; an outflow is deducted from the front (oldest first), draining
  lots fully or partially as needed.
- A lot remembers which transaction it came from, and that transaction's
  partition_date, to later look up its counterparties.
- attribute_window explains every outflow inside a query window in one
  replay pass, and hands back the leftover queue with it;
  attribute_outflow explains a single outflow (used by the recursive hop
  and the CLI).
"""

import argparse
from dataclasses import dataclass
from datetime import date

import duckdb

from backend import chains, db
from backend.chains import ChainInfo
from backend.engine.balance import find_replay_start, running_balance
from backend.engine.counterparties import attribute_deposit
from backend.engine.datasource import PassbookEntry, fetch_passbook, fetch_passbook_until
from backend.timeutil import utc_day, window_bounds


@dataclass
class QueueLot:
    """A deposit still (partly) unspent, sitting in the queue.

    (block_number, tx_index) is where the transaction sits on the chain,
    so every participant's ledger row for it carries the same pair. A
    later recursive hop reuses it to find a payer's own passbook position
    instead of querying for it.
    block_timestamp: whether the deposit is inside the query window.
    deposited vs remaining: how much of the lot is left, so a partly
    drained lot can be told from an untouched one."""
    tx_sid: str
    partition_date: date
    block_number: int
    tx_index: int
    block_timestamp: int
    deposited: int
    remaining: int


@dataclass(frozen=True)
class AttributedSource:
    """One deposit (or part of it) that funded an outflow."""
    tx_sid: str
    partition_date: date
    block_number: int
    tx_index: int
    block_timestamp: int
    amount: int


@dataclass
class WindowAttribution:
    """What one window replay pass produces.

    outflows: each outflow in the window with the deposits that funded it.
    final_queue: what the queue still holds when the walk ends, the
    deposits no outflow (fully) spent. The in-window ones get their payers
    drawn as extra edges."""
    outflows: list[tuple[PassbookEntry, list[AttributedSource]]]
    final_queue: list[QueueLot]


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
                entry.block_number, entry.tx_index,
                entry.block_timestamp, entry.net, entry.net,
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
            lot.tx_sid, lot.partition_date, lot.block_number, lot.tx_index,
            lot.block_timestamp, taken
        ))
        if lot.remaining == 0:
            queue.pop(0)
    return breakdown


def attribute_window(
    entries: list[PassbookEntry], replay_start: int, window_start_ts: int
) -> WindowAttribution:
    """Explain every outflow inside the query window in one replay pass.

    Walks entries from replay_start to the end: deposits join the queue,
    outflows drain it, and what an outflow drains is its funding
    breakdown. Outflows before window_start_ts still drain, they just go
    unreported (their money is spent either way). The rest are reported
    in passbook order, along with whatever the queue still holds at the
    end.

    entries must already stop at the window end (fetch_passbook's
    before_ts does this), so only the window start is needed here."""
    queue: list[QueueLot] = []
    results: list[tuple[PassbookEntry, list[AttributedSource]]] = []
    for entry in entries[replay_start:]:
        if entry.net > 0:
            queue.append(QueueLot(
                entry.tx_sid, entry.partition_date,
                entry.block_number, entry.tx_index,
                entry.block_timestamp, entry.net, entry.net,
            ))
        elif entry.net < 0:
            breakdown = _drain_fifo(queue, -entry.net)
            if entry.block_timestamp >= window_start_ts:
                results.append((entry, breakdown))
    return WindowAttribution(outflows=results, final_queue=queue)


def trace_lot_forward(
    entries: list[PassbookEntry], replay_start: int, tx_sid: str
) -> list[tuple[PassbookEntry, int]]:
    """Replay forward and watch one deposit being spent.

    Returns the outflows that drew on the deposit tx_sid brought in, with
    the amount each took from it, in passbook order.

    entries must run past that deposit, since the point is what happened
    afterwards; the caller decides how far. The walk stops once the deposit 
    is spent to the last unit: a drained lot leaves the queue, so no later 
    outflow can take from it."""
    queue: list[QueueLot] = []
    taken: list[tuple[PassbookEntry, int]] = []
    deposited, spent = None, 0

    for entry in entries[replay_start:]:
        if entry.net > 0:
            queue.append(QueueLot(
                entry.tx_sid, entry.partition_date,
                entry.block_number, entry.tx_index,
                entry.block_timestamp, entry.net, entry.net,
            ))
            if entry.tx_sid == tx_sid:
                deposited = entry.net
        elif entry.net < 0:
            for source in _drain_fifo(queue, -entry.net):
                if source.tx_sid == tx_sid:
                    taken.append((entry, source.amount))
                    spent += source.amount
            if spent == deposited:
                break
    return taken


def harvest_residuals(
    queue: list[QueueLot], window_start_ts: int
) -> list[QueueLot]:
    """Pick the in-window deposits out of the window-end queue.

    These are the residuals: money that arrived inside the window and no
    outflow spent, drawn as extra payer edges. Pre-window lots are
    dropped. They did not arrive inside the window, and the part of them
    that was spent already shows up in an outflow's breakdown."""
    return [lot for lot in queue if lot.block_timestamp >= window_start_ts]


def verify_window(
    entries: list[PassbookEntry], window_start_ts: int, result: WindowAttribution
) -> list[str]:
    """Check that every in-window deposit adds up:
    (what outflows took from it) + (what the queue still holds) = deposited.

    Pre-window deposits are skipped: their pre-window spending goes
    unreported, so the check would wrongly flag them. Returns one message
    per deposit that fails, empty when all pass."""
    spent: dict[str, int] = {}
    for _, breakdown in result.outflows:
        for source in breakdown:
            spent[source.tx_sid] = spent.get(source.tx_sid, 0) + source.amount
    left = {lot.tx_sid: lot.remaining for lot in result.final_queue}

    messages = []
    for entry in entries:
        if entry.net <= 0 or entry.block_timestamp < window_start_ts:
            continue
        taken, residual = spent.get(entry.tx_sid, 0), left.get(entry.tx_sid, 0)
        if taken + residual != entry.net:
            messages.append(
                f"{entry.tx_sid}: deposited {entry.net}, spent {taken}, "
                f"residual {residual}, off by {entry.net - taken - residual}"
            )
    return messages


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


def _lot_state(lot: QueueLot) -> str:
    return "untouched" if lot.remaining == lot.deposited else "partly spent"


def _print_source(source: AttributedSource) -> None:
    print(f"  {source.amount:>16}  <- {source.tx_sid} "
          f"(block {source.block_number}/{source.tx_index}, {source.partition_date})")


def _print_breakdown(breakdown: list[AttributedSource]) -> None:
    for source in breakdown:
        _print_source(source)


def _print_payers(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    seed_address: str,
    tx_sid: str,
    partition_date: date,
    amount: int,
    indent: str,
) -> None:
    """Open the deposit's transaction and print who paid `amount` of it."""
    payers = attribute_deposit(conn, chain, seed_address, tx_sid, partition_date, amount)
    if not payers:
        print(f"{indent}no other net payers (mint), points at the mint node")
        return
    for address, share in payers:
        print(f"{indent}{str(share):>16} ({float(share):.4f})  <- {address}")


def _print_window_report(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    seed_address: str,
    entries: list[PassbookEntry],
    result: WindowAttribution,
    window_start_ts: int,
) -> None:
    """The window mode's full printout: every in-window outflow with its
    funding deposits and their payers, the window-end queue, the residual
    in-window deposits with their payers, and the deposit reconciliation."""
    print(f"Outflows in window: {len(result.outflows)}")
    for entry, breakdown in result.outflows:
        print(f"{utc_day(entry.block_timestamp)} {entry.net} (tx {entry.tx_sid}, "
              f"block {entry.block_number}/{entry.tx_index})")
        for source in breakdown:
            _print_source(source)
            _print_payers(conn, chain, seed_address, source.tx_sid,
                          source.partition_date, source.amount, indent=" " * 8)

    print(f"Queue at window end: {len(result.final_queue)} lots")
    for lot in result.final_queue:
        in_window = lot.block_timestamp >= window_start_ts
        print(f"  {utc_day(lot.block_timestamp)} {lot.remaining:>16} of {lot.deposited} left "
              f"({_lot_state(lot)}, {'in window' if in_window else 'pre-window'}) "
              f"tx {lot.tx_sid} (block {lot.block_number}/{lot.tx_index})")

    residuals = harvest_residuals(result.final_queue, window_start_ts)
    print(f"Residual in-window deposits: {len(residuals)}")
    for lot in residuals:
        print(f"{utc_day(lot.block_timestamp)}  residual {lot.remaining} of {lot.deposited} "
              f"({_lot_state(lot)})  tx {lot.tx_sid}")
        _print_payers(conn, chain, seed_address, lot.tx_sid,
                      lot.partition_date, lot.remaining, indent=" " * 2)

    problems = verify_window(entries, window_start_ts, result)
    print(f"\nIn-window deposits accounted for: "
          f"{'yes' if not problems else str(len(problems)) + ' do not add up'}")
    for message in problems:
        print(f"  {message}")


def main() -> None:
    """Usage:
      python -m backend.engine.queue_replay ADDR --at 825310 0
          single-outflow mode: attribute the outflow at (block 825310,
          tx_index 0); both numbers are in the passbook printout.
          Add --chain to also print each funding deposit's payers
      python -m backend.engine.queue_replay ADDR --chain bitcoin --window-start 2009-01-10 --window-end 2009-01-20
          window mode: attribute every outflow inside the window and list
          the residual in-window deposits with their payers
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
    parser.add_argument("--chain", default=None,
                        help="chain id, e.g. bitcoin; needed to open the raw day"
                             " files when looking up payers. Required in window"
                             " mode, optional with --at (payers printed if given)")
    args = parser.parse_args()

    if (args.at is None) == (args.window_start is None):
        parser.error("give exactly one of --at or --window-start")
    if args.window_end is not None and args.window_start is None:
        parser.error("--window-end only makes sense with --window-start")
    if args.window_start is not None and args.chain is None:
        parser.error("--chain is required with --window-start")

    if args.at is not None:
        until_block, until_tx_index = args.at
        chain = chains.get(args.chain) if args.chain is not None else None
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
            if chain is None:
                _print_breakdown(breakdown)
            else:
                for source in breakdown:
                    _print_source(source)
                    _print_payers(conn, chain, args.address, source.tx_sid,
                                  source.partition_date, source.amount, indent=" " * 8)
        return

    assert args.window_start is not None  # guaranteed by the mode check above
    window_start_ts, before_ts = window_bounds(args.window_start, args.window_end)
    chain = chains.get(args.chain)

    with db.connect(read_only=True) as conn:
        entries = fetch_passbook(conn, args.address, args.token, before_ts)
        balances = running_balance(args.address, entries)
        replay_start = find_replay_start(entries, balances, window_start_ts)

        result = attribute_window(entries, replay_start, window_start_ts)
        print(f"Replay start: entry {replay_start}")
        _print_window_report(conn, chain, args.address, entries, result, window_start_ts)


if __name__ == "__main__":
    main()
