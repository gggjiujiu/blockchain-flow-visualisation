"""Running balance and zero-point search on a passbook.

- Pure functions over PassbookEntry lists; no SQL here.
- Accumulating a balance below zero raises: spending money that never
  arrived means the raw data is missing deposits.
- The replay start is the entry after the last balance==0 position
  before the window start; an address that never hit zero replays from
  its first entry (balance is implicitly zero before birth).
"""

import argparse
from datetime import date, datetime, timedelta, timezone

from backend import db
from backend.engine.datasource import PassbookEntry, fetch_passbook


def running_balance(address_sid: str, entries: list[PassbookEntry]) -> list[int]:
    """Balance after each entry, in passbook order."""
    balances = []
    balance = 0
    for i, entry in enumerate(entries):
        balance += entry.net
        if balance < 0:
            raise RuntimeError(
                f"negative balance for {address_sid}: {balance} after entry {i} "
                f"(block {entry.block_number}, tx {entry.tx_sid}, "
                f"partition {entry.partition_date})"
            )
        balances.append(balance)
    return balances


def find_replay_start(
    entries: list[PassbookEntry],
    balances: list[int],
    window_start_ts: int | None = None,
) -> int:
    """Index of the first entry the queue replay must process.

    Scans entries before window_start_ts (all entries when None) and
    returns the index right after the last balance==0 position; 0 when
    the balance never hit zero in that stretch."""
    start = 0
    for i, (entry, balance) in enumerate(zip(entries, balances)):
        if window_start_ts is not None and entry.block_timestamp >= window_start_ts:
            break
        if balance == 0:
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
    print(f"{'#':>4} {'date':<12} {'block':>7} {'tx#':>4} {'net':>16} {'balance':>16}"
          f"  {'partition':<12}  tx_sid")
    for i, (entry, balance) in enumerate(zip(entries, balances)):
        day = datetime.fromtimestamp(entry.block_timestamp, tz=timezone.utc).date()
        marker = "  <- zero" if balance == 0 else ""
        print(f"{i:>4} {day.isoformat():<12} {entry.block_number:>7} {entry.tx_index:>4}"
              f" {entry.net:>16} {balance:>16}"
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
    parser.add_argument("--token", default=None, help="token_sid filter (multi-token chains)")
    parser.add_argument("--window-start", type=date.fromisoformat, default=None,
                        help="window start date (UTC); zero point is searched before it")
    parser.add_argument("--window-end", type=date.fromisoformat, default=None,
                        help="window end date (UTC, inclusive); entries after it are"
                             " irrelevant for inbound tracing and left out")
    args = parser.parse_args()

    def midnight_utc(d: date) -> int:
        return int(datetime.combine(d, datetime.min.time(), tzinfo=timezone.utc).timestamp())

    window_ts = midnight_utc(args.window_start) if args.window_start is not None else None
    before_ts = midnight_utc(args.window_end + timedelta(days=1)) if args.window_end is not None else None

    with db.connect(read_only=True) as conn:
        entries = fetch_passbook(conn, args.address, args.token, before_ts)
    balances = running_balance(args.address, entries)
    replay_start = find_replay_start(entries, balances, window_ts)
    print_balances(args.address, entries, balances, replay_start)


if __name__ == "__main__":
    main()
