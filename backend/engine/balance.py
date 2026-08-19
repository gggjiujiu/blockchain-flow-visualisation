"""Running balance and zero-point search on a passbook.

- Pure functions over PassbookEntry lists; no SQL here.
- Accumulating a balance below zero raises: spending money that never
  arrived means the raw data is missing deposits. Both functions here
  check it, so a caller that only wants the replay start does not have
  to walk the passbook twice.
- The replay start is the entry after the last balance==0 position
  before the window start; an address that never hit zero replays from
  its first entry (balance is implicitly zero before birth).
"""

import argparse
from datetime import date

from backend import chains, db
from backend.engine.datasource import PassbookEntry, fetch_passbook
from backend.timeutil import midnight_utc, utc_day, window_end_bound


def _negative_balance(
    address_sid: str, index: int, entry: PassbookEntry, balance: int
) -> RuntimeError:
    return RuntimeError(
        f"negative balance for {address_sid}: {balance} after entry {index} "
        f"(block {entry.block_number}, tx {entry.tx_sid}, "
        f"partition {entry.partition_date})"
    )


def running_balance(address_sid: str, entries: list[PassbookEntry]) -> list[int]:
    """Balance after each entry, in passbook order."""
    balances = []
    balance = 0
    for i, entry in enumerate(entries):
        balance += entry.net
        if balance < 0:
            raise _negative_balance(address_sid, i, entry, balance)
        balances.append(balance)
    return balances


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


def print_balances(
    address_sid: str,
    entries: list[PassbookEntry],
    balances: list[int],
    replay_start: int,
) -> None:
    print(f"Passbook for {address_sid}: {len(entries)} entries")
    if not entries:
        return
    # Amounts are as wide as the token needs: a token with 18 decimals runs
    # to 20-odd digits, and the odd one to 78.
    net_width = max(len(str(entry.net)) for entry in entries)
    balance_width = max(len(str(balance)) for balance in balances)
    print(f"{'#':>4} {'date':<12} {'block':>7} {'tx#':>4} {'pair':>5}"
          f" {'net':>{net_width}} {'balance':>{balance_width}}"
          f"  {'partition':<12}  tx_sid")
    for i, (entry, balance) in enumerate(zip(entries, balances)):
        day = utc_day(entry.block_timestamp)
        marker = "  <- zero" if balance == 0 else ""
        print(f"{i:>4} {day:<12} {entry.block_number:>7} {entry.tx_index:>4}"
              f" {entry.pair_index:>5} {entry.net:>{net_width}} {balance:>{balance_width}}"
              f"  {entry.partition_date.isoformat():<12}  {entry.tx_sid}{marker}")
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
    balances = running_balance(args.address, entries)
    replay_start = find_replay_start(args.address, entries, window_ts)
    print_balances(args.address, entries, balances, replay_start)


if __name__ == "__main__":
    main()
