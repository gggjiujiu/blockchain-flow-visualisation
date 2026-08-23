"""Queue replay: attribute outflows to the deposits that funded them.

- From replay_start onward: a deposit becomes a new lot at the back of the
  queue; an outflow is deducted by the caller's chosen method, draining
  lots fully or partially as needed.
- A lot remembers which transaction it came from, and that transaction's
  partition_date, to later look up its counterparties.
- attribute_window explains every outflow inside a query window in one
  replay pass, and hands back the leftover queue with it;
  attribute_outflow explains a single outflow (used by the recursive hop
  and the CLI).
"""

import argparse
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

import duckdb

from backend import chains, db
from backend.chains import ChainInfo
from backend.engine.balance import cover_shortfalls, find_replay_start
from backend.engine.counterparties import attribute_deposit, take
from backend.engine.datasource import PassbookEntry, fetch_passbook, fetch_passbook_until
from backend.engine.edges import is_unrecorded
from backend.timeutil import utc_day, window_bounds


@dataclass
class QueueLot:
    """A deposit still (partly) unspent, sitting in the queue.

    (block_number, tx_index) is where the transaction sits on the chain,
    so every participant's ledger row for it carries the same pair. A
    later recursive hop reuses it to find a payer's own passbook position
    instead of querying for it. pair_index says which transfer of that
    transaction the deposit was, so two deposits from one transaction stay
    apart.
    block_timestamp: whether the deposit is inside the query window.
    deposited vs remaining: how much of the lot is left, so a partly
    drained lot can be told from an untouched one."""
    tx_sid: str
    partition_date: date
    block_number: int
    tx_index: int
    pair_index: int
    block_timestamp: int
    deposited: int
    remaining: int


def _lot(entry: PassbookEntry) -> QueueLot:
    """A fresh lot for a deposit, holding all of it."""
    return QueueLot(
        entry.tx_sid, entry.partition_date, entry.block_number,
        entry.tx_index, entry.pair_index, entry.block_timestamp,
        entry.net, entry.net,
    )


@dataclass(frozen=True)
class AttributedSource:
    """One deposit (or part of it) that funded an outflow."""
    tx_sid: str
    partition_date: date
    block_number: int
    tx_index: int
    pair_index: int
    block_timestamp: int
    amount: int


# Takes `amount` out of the queue and reports which lots gave it up,
# adding up to exactly `amount`. Implementations live in methods.py.
Drain = Callable[[list[QueueLot], int], list[AttributedSource]]


@dataclass
class WindowAttribution:
    """What one window replay pass produces.

    outflows: each outflow in the window with the deposits that funded it.
    final_queue: what the queue still holds when the walk ends, the
    deposits no outflow (fully) spent. The in-window ones get their payers
    drawn as extra edges."""
    outflows: list[tuple[PassbookEntry, list[AttributedSource]]]
    final_queue: list[QueueLot]


def replay(
    entries: list[PassbookEntry], replay_start: int, target_index: int, drain: Drain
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
            queue.append(_lot(entry))
        else:
            drain(queue, -entry.net)
    return queue


def attribute_window(
    entries: list[PassbookEntry], replay_start: int, window_start_ts: int,
    drain: Drain,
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
            queue.append(_lot(entry))
        elif entry.net < 0:
            breakdown = drain(queue, -entry.net)
            if entry.block_timestamp >= window_start_ts:
                results.append((entry, breakdown))
    return WindowAttribution(outflows=results, final_queue=queue)


def trace_lot_forward(
    entries: list[PassbookEntry], replay_start: int, tx_sid: str,
    pair_index: int, drain: Drain,
) -> list[tuple[PassbookEntry, int]]:
    """Replay forward and watch one deposit being spent.

    Returns the outflows that drew on the deposit (tx_sid, pair_index)
    brought in, with the amount each took from it, in passbook order. Both
    halves of that name are needed: one transaction can deposit into the
    same address more than once, and those deposits are spent separately.

    entries must run past that deposit, since the point is what happened
    afterwards; the caller decides how far. The walk stops once the deposit
    is spent to the last unit: a drained lot leaves the queue, so no later
    outflow can take from it."""
    lot_id = (tx_sid, pair_index)
    queue: list[QueueLot] = []
    taken: list[tuple[PassbookEntry, int]] = []
    deposited, spent = None, 0

    for entry in entries[replay_start:]:
        if entry.net > 0:
            queue.append(_lot(entry))
            if (entry.tx_sid, entry.pair_index) == lot_id:
                deposited = entry.net
        elif entry.net < 0:
            for source in drain(queue, -entry.net):
                if (source.tx_sid, source.pair_index) == lot_id:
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
    per deposit that fails, empty when all pass.

    Deposits are counted per (tx_sid, pair_index), since one transaction
    can deposit into the same address more than once."""
    spent: dict[tuple[str, int], int] = {}
    for _, breakdown in result.outflows:
        for source in breakdown:
            lot_id = (source.tx_sid, source.pair_index)
            spent[lot_id] = spent.get(lot_id, 0) + source.amount
    left = {(lot.tx_sid, lot.pair_index): lot.remaining for lot in result.final_queue}

    messages = []
    for entry in entries:
        if entry.net <= 0 or entry.block_timestamp < window_start_ts:
            continue
        lot_id = (entry.tx_sid, entry.pair_index)
        taken, residual = spent.get(lot_id, 0), left.get(lot_id, 0)
        if taken + residual != entry.net:
            messages.append(
                f"{entry.tx_sid} pair {entry.pair_index}: deposited {entry.net}, "
                f"spent {taken}, residual {residual}, "
                f"off by {entry.net - taken - residual}"
            )
    return messages


def attribute_outflow(
    entries: list[PassbookEntry], replay_start: int, target_index: int, drain: Drain
) -> list[AttributedSource]:
    """Attribute the outflow at target_index to its funding deposits.
    The returned amounts add up to exactly the outflow, no more and no less."""
    target = entries[target_index]
    if target.net >= 0:
        raise ValueError(f"entry {target_index} is not an outflow (net={target.net})")

    queue = replay(entries, replay_start, target_index, drain)
    return drain(queue, -target.net)


def _lot_state(lot: QueueLot) -> str:
    return "untouched" if lot.remaining == lot.deposited else "partly spent"


def _print_source(source: AttributedSource) -> None:
    print(f"  {source.amount:>16}  <- {source.tx_sid} "
          f"(block {source.block_number}/{source.tx_index}, {source.partition_date})")


def _print_payers(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    seed_address: str,
    tx_sid: str,
    pair_index: int,
    partition_date: date,
    amount: int,
    token_sid: str | None,
    indent: str,
) -> None:
    """Open the deposit's transfer and print who paid `amount` of it."""
    if is_unrecorded(tx_sid):
        print(f"{indent}money the data never records arriving, "
              f"points at the unrecorded node")
        return
    payers = take(
        attribute_deposit(conn, chain, seed_address, tx_sid, pair_index,
                          partition_date, token_sid),
        amount,
    )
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
    token_sid: str | None,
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
                          source.pair_index, source.partition_date,
                          source.amount, token_sid, indent=" " * 8)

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
        _print_payers(conn, chain, seed_address, lot.tx_sid, lot.pair_index,
                      lot.partition_date, lot.remaining, token_sid, indent=" " * 2)

    problems = verify_window(entries, window_start_ts, result)
    print(f"\nIn-window deposits accounted for: "
          f"{'yes' if not problems else str(len(problems)) + ' do not add up'}")
    for message in problems:
        print(f"  {message}")


def main() -> None:
    """Usage:
      python -m backend.engine.queue_replay ADDR --chain bitcoin --method fifo \\
          --at 825310 0
          single-outflow mode: attribute the outflow at (block 825310,
          tx_index 0), adding --pair when the transaction holds several
          transfers. The passbook printout has all three numbers
      python -m backend.engine.queue_replay ADDR --chain bitcoin --method fifo \\
          --window-start 2009-01-10 --window-end 2009-01-20
          window mode: attribute every outflow inside the window and list
          the residual in-window deposits with their payers
          (--window-end optional, defaults to the end of the data)
    """
    # Imported here, not at the top: methods.py imports this module, so the
    # two cannot import each other. Only the CLI turns a name into a function.
    from backend.engine import methods

    parser = argparse.ArgumentParser(
        description="Attribute outflows to their funding deposits: "
                    "one entry (--at) or a whole window (--window-start)"
    )
    parser.add_argument("address", help="address_sid as stored in the ledger")
    parser.add_argument("--method", required=True, choices=methods.all_ids(),
                        help="which deposits a spend draws on")
    parser.add_argument("--at", nargs=2, type=int, default=None,
                        metavar=("BLOCK", "TX_INDEX"),
                        help="single-outflow mode: the outflow entry's position")
    parser.add_argument("--pair", type=int, default=0,
                        help="--at only: which transfer of the transaction,"
                             " 0 on a netted chain (default %(default)s)")
    parser.add_argument("--window-start", type=date.fromisoformat, default=None,
                        help="window mode: window start date (UTC)")
    parser.add_argument("--window-end", type=date.fromisoformat, default=None,
                        help="window mode: window end date (UTC, inclusive)")
    parser.add_argument("--token", default=None, help="token_sid filter (multi-token chains)")
    parser.add_argument("--chain", required=True, help="chain id, e.g. bitcoin")
    args = parser.parse_args()
    drain = methods.get(args.method)
    chain = chains.get(args.chain)

    if (args.at is None) == (args.window_start is None):
        parser.error("give exactly one of --at or --window-start")
    if args.window_end is not None and args.window_start is None:
        parser.error("--window-end only makes sense with --window-start")

    if args.at is not None:
        until_block, until_tx_index = args.at
        with db.connect(read_only=True) as conn:
            # Covered the way a query covers it, so the CLI replays what a
            # query would. A synthetic row goes in front of the outflow it
            # covers, so the traced entry is still the last one.
            entries = cover_shortfalls(fetch_passbook_until(
                conn, chain, args.address, until_block, until_tx_index,
                args.pair, token_sid=args.token,
            ))
            if not entries:
                raise SystemExit(f"no entry at or before block {until_block}/{until_tx_index}")
            target_index = len(entries) - 1
            target = entries[target_index]
            if (target.block_number, target.tx_index,
                    target.pair_index) != (until_block, until_tx_index, args.pair):
                raise SystemExit(
                    f"no entry exactly at block {until_block}/{until_tx_index} "
                    f"pair {args.pair}; closest earlier one is block "
                    f"{target.block_number}/{target.tx_index} pair {target.pair_index}"
                )

            replay_start = find_replay_start(args.address, entries, end=target_index)
            breakdown = attribute_outflow(entries, replay_start, target_index, drain)

            print(f"Outflow at block {until_block}/{until_tx_index}: "
                  f"{target.net} (tx {target.tx_sid})")
            print(f"Replay start: entry {replay_start}")
            for source in breakdown:
                _print_source(source)
                _print_payers(conn, chain, args.address, source.tx_sid,
                              source.pair_index, source.partition_date,
                              source.amount, args.token, indent=" " * 8)
        return

    assert args.window_start is not None  # guaranteed by the mode check above
    window_start_ts, before_ts = window_bounds(args.window_start, args.window_end)

    with db.connect(read_only=True) as conn:
        entries = cover_shortfalls(
            fetch_passbook(conn, chain, args.address, args.token, before_ts)
        )
        replay_start = find_replay_start(args.address, entries, window_start_ts)

        result = attribute_window(entries, replay_start, window_start_ts, drain)
        print(f"Replay start: entry {replay_start}")
        _print_window_report(conn, chain, args.address, entries, result,
                             window_start_ts, args.token)


if __name__ == "__main__":
    main()
