"""Running balance, shortfall covering and zero-point search on a passbook.

- Pure functions over PassbookEntry lists; no SQL here.
- A passbook can spend money it was never recorded receiving, because a
  token contract can write a balance without emitting a transfer. Every
  caller runs cover_shortfalls over a passbook before replaying it, which
  tops the balance up at the moment it would go negative, so the queue
  replay and everything after it need no notion of a missing deposit.
- Accumulating a balance below zero therefore raises: covering makes it
  impossible, so it means a caller skipped that step. Both running_balance
  and find_replay_start check it, so a caller that only wants the replay
  start does not have to walk the passbook twice.
- The replay start is the entry after the last balance==0 position
  before the window start; an address that never hit zero replays from
  its first entry (balance is implicitly zero before birth).
"""

import argparse
from datetime import date

from backend import chains, db
from backend.engine.datasource import PassbookEntry, fetch_passbook
from backend.engine.edges import is_unrecorded, unrecorded_tx_sid
from backend.timeutil import midnight_utc, utc_day, window_end_bound


def _negative_balance(
    address_sid: str, index: int, entry: PassbookEntry, balance: int
) -> RuntimeError:
    return RuntimeError(
        f"negative balance for {address_sid}: {balance} after entry {index} "
        f"(block {entry.block_number}, tx {entry.tx_sid}, "
        f"partition {entry.partition_date})"
    )


def cumulative(entries: list[PassbookEntry]) -> list[int]:
    """Balance after each entry, in passbook order, negative allowed.

    Only a printout of an uncovered passbook wants this, to show where the
    data falls short. Anything that goes on to replay uses running_balance,
    whose check must not be skipped."""
    balances = []
    balance = 0
    for entry in entries:
        balance += entry.net
        balances.append(balance)
    return balances


def running_balance(address_sid: str, entries: list[PassbookEntry]) -> list[int]:
    """Balance after each entry, in passbook order."""
    balances = cumulative(entries)
    for i, (entry, balance) in enumerate(zip(entries, balances)):
        if balance < 0:
            raise _negative_balance(address_sid, i, entry, balance)
    return balances


def cover_shortfalls(entries: list[PassbookEntry]) -> list[PassbookEntry]:
    """The passbook with a synthetic deposit wherever it spends money it
    was never recorded receiving.

    A shortfall means the queue is empty and the outflow still wants more,
    so the covering deposit is exactly that difference and the balance
    lands on zero right after the outflow. Covering at the moment of need
    claims nothing about when the money arrived beyond what was observed,
    and the total added comes to the same as topping the whole passbook up
    at its front: the lowest point it ever reaches.

    A synthetic row borrows the position and the time of the outflow it
    covers, since that is the moment the money was needed, and only its
    tx_sid is its own. Its place in the list is what puts it before that
    outflow, so the result must not be reordered.

    A passbook with nothing to cover comes back as the list that went in,
    which must therefore not be modified in place."""
    covered: list[PassbookEntry] | None = None
    balance = 0
    for i, entry in enumerate(entries):
        if entry.net < 0 and -entry.net > balance:
            if covered is None:
                covered = list(entries[:i])
            covered.append(_synthetic(entry, -entry.net - balance))
            balance = -entry.net
        if covered is not None:
            covered.append(entry)
        balance += entry.net
    return entries if covered is None else covered


def _synthetic(outflow: PassbookEntry, amount: int) -> PassbookEntry:
    return PassbookEntry(
        block_number=outflow.block_number,
        tx_index=outflow.tx_index,
        pair_index=outflow.pair_index,
        tx_sid=unrecorded_tx_sid(outflow.block_number, outflow.tx_index,
                                 outflow.pair_index),
        net=amount,
        block_timestamp=outflow.block_timestamp,
        partition_date=outflow.partition_date,
    )


def find_replay_start(
    address_sid: str,
    entries: list[PassbookEntry],
    window_start_ts: int | None = None,
    end: int | None = None,
) -> int:
    """Index of the first entry the queue replay must process.

    Returns the index right after the last balance==0 position, or 0 when
    the balance never hit zero. Only entries the replay may skip can
    supply that position: those before window_start_ts, and those before
    index `end`. Callers give one or the other, whichever way they know
    where the part being explained begins.

    The whole passbook is still walked, because the balance check must
    cover the entries past that boundary too."""
    start = 0
    balance = 0
    for i, entry in enumerate(entries):
        balance += entry.net
        if balance < 0:
            raise _negative_balance(address_sid, i, entry, balance)
        skippable = (
            (end is None or i < end)
            and (window_start_ts is None or entry.block_timestamp < window_start_ts)
        )
        if skippable and balance == 0:
            start = i + 1
    return start


def print_balances(entries: list[PassbookEntry], balances: list[int]) -> None:
    """One passbook table: every entry with the balance after it, marking
    the positions that mean something. A zero is where a replay may start;
    a negative balance is what covering is there to remove, so seeing one
    means this is the passbook as the data left it."""
    if not entries:
        return
    # Amounts are as wide as the token needs: a token with 18 decimals runs
    # to 20-odd digits, and the odd one to 78.
    net_width = max(len("net"), *(len(str(entry.net)) for entry in entries))
    balance_width = max(len("balance"), *(len(str(balance)) for balance in balances))
    print(f"{'#':>4} {'date':<12} {'block':>7} {'tx#':>4} {'pair':>5}"
          f" {'net':>{net_width}} {'balance':>{balance_width}}"
          f"  {'partition':<12}  tx_sid")
    for i, (entry, balance) in enumerate(zip(entries, balances)):
        day = utc_day(entry.block_timestamp)
        if balance < 0:
            marker = "  <- negative"
        elif balance == 0:
            marker = "  <- zero"
        else:
            marker = ""
        print(f"{i:>4} {day:<12} {entry.block_number:>7} {entry.tx_index:>4}"
              f" {entry.pair_index:>5} {entry.net:>{net_width}} {balance:>{balance_width}}"
              f"  {entry.partition_date.isoformat():<12}  {entry.tx_sid}{marker}")


def print_shortfalls(
    entries: list[PassbookEntry],
    balances: list[int],
    covered: list[PassbookEntry],
) -> None:
    """What the data was missing, read off the two passbooks. The total
    added always comes to the lowest balance reached, so the two numbers
    disagreeing means the covering is wrong."""
    if covered is entries:
        print("No shortfalls to cover.")
        return
    lowest = min(balances)
    synthetic = [entry for entry in covered if is_unrecorded(entry.tx_sid)]
    print(f"Lowest balance: {lowest} (entry {balances.index(lowest)}).  "
          f"Shortfalls: {len(synthetic)}, "
          f"total {sum(entry.net for entry in synthetic)}.")


def print_replay_start(replay_start: int) -> None:
    if replay_start == 0:
        print("Replay start: entry 0 (never hit zero before the window)")
    else:
        print(f"Replay start: entry {replay_start} "
              f"(zero point at entry {replay_start - 1})")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Print an address's passbook with running balance and zero point"
    )
    parser.add_argument("address", help="address_sid as stored in the ledger")
    parser.add_argument("--chain", required=True, help="chain id, e.g. bitcoin")
    parser.add_argument("--token", default=None, help="token_sid filter (multi-token chains)")
    parser.add_argument("--window-start", type=date.fromisoformat, default=None,
                        help="window start date (UTC); zero point is searched before it")
    parser.add_argument("--window-end", type=date.fromisoformat, default=None,
                        help="window end date (UTC, inclusive); entries after it are"
                             " irrelevant for inbound tracing and left out")
    args = parser.parse_args()

    window_ts = midnight_utc(args.window_start) if args.window_start is not None else None
    before_ts = window_end_bound(args.window_end)

    with db.connect(read_only=True) as conn:
        entries = fetch_passbook(conn, chains.get(args.chain), args.address,
                                 args.token, before_ts)

    # Both passbooks are printed: the first says what the data holds, the
    # second says what the engine actually replays.
    print(f"Passbook for {args.address}: {len(entries)} entries")
    balances = cumulative(entries)
    print_balances(entries, balances)
    covered = cover_shortfalls(entries)
    print_shortfalls(entries, balances, covered)

    if covered is not entries:
        synthetic = sum(1 for entry in covered if is_unrecorded(entry.tx_sid))
        print(f"\nAfter covering: {len(covered)} entries ({synthetic} synthetic)")
        print_balances(covered, running_balance(args.address, covered))
    print_replay_start(find_replay_start(args.address, covered, window_ts))


if __name__ == "__main__":
    main()
