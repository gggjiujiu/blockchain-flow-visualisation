"""One hop away from the seed, in either direction.

- Upstream (trace_spend): a payer put part of the money into a deposit we
  are explaining. Replay their passbook up to that transaction to find
  what funded their own spend.
- Downstream (trace_onward): we handed money to someone. Replay their
  passbook onward from that deposit to find which of their later outflows
  spent it, and how much of it is still sitting there.
- Either way the money being traced is usually only part of the
  counterparty's own spend or deposit, so every amount comes back scaled
  by that share.
- trace_upstream is a thin wrapper that fetches the passbook before
  calling trace_spend, for callers holding only an address and a position.
"""

import argparse
from bisect import bisect_left
from dataclasses import dataclass
from datetime import date
from fractions import Fraction

import duckdb

from backend import db
from backend.engine.balance import find_replay_start, running_balance
from backend.engine.datasource import (
    PassbookEntry,
    fetch_bounded_passbook,
    fetch_passbook_until,
)
from backend.engine.queue_replay import attribute_outflow, trace_lot_forward
from backend.timeutil import utc_time, window_end_bound


@dataclass(frozen=True)
class ScaledSource:
    """One funding source, scaled to the portion of a contribution being traced."""
    tx_sid: str
    partition_date: date
    block_number: int
    tx_index: int
    block_timestamp: int
    amount: Fraction


@dataclass(frozen=True)
class SpentPortion:
    """One outflow that spent part of the money being traced."""
    outflow: PassbookEntry
    amount: Fraction


@dataclass(frozen=True)
class OnwardTrail:
    """Where traced money went after it arrived.

    spent: the outflows that took it, in passbook order.
    remaining: what none of them touched, still held at the end of the
    passbook given, which for outbound means the window's end."""
    spent: list[SpentPortion]
    remaining: Fraction


def trace_upstream(
    conn: duckdb.DuckDBPyConnection,
    payer_address: str,
    tx_sid: str,
    block_number: int,
    tx_index: int,
    contribution: Fraction,
    token_sid: str | None = None,
) -> list[ScaledSource]:
    """Find who funded payer_address's own net spend in the transaction at
    (block_number, tx_index), scaled to the portion (contribution) that
    actually funded the deposit being explained. Fetches the payer's
    passbook itself; a caller holding one already calls trace_spend."""
    entries = fetch_passbook_until(
        conn, payer_address, block_number, tx_index, token_sid
    )
    return trace_spend(
        entries, payer_address, tx_sid, block_number, tx_index, contribution
    )


def trace_spend(
    entries: list[PassbookEntry],
    payer_address: str,
    tx_sid: str,
    block_number: int,
    tx_index: int,
    contribution: Fraction,
) -> list[ScaledSource]:
    """The same hop, computed from a passbook already in hand.

    entries must end at the transaction being traced, which is what a
    fetch bounded by its position gives. Anything later has no business
    in the replay anyway, money that arrived after a spend cannot have
    funded it."""
    if not entries:
        raise RuntimeError(
            f"{payer_address} has no passbook entry at or before "
            f"block {block_number}/{tx_index}"
        )
    target_index = len(entries) - 1
    target = entries[target_index]

    if (target.block_number, target.tx_index) != (block_number, tx_index):
        raise RuntimeError(
            f"{payer_address}'s passbook ends at block "
            f"{target.block_number}/{target.tx_index}, not at the traced "
            f"block {block_number}/{tx_index}, a position mismatch"
        )
    if target.tx_sid != tx_sid:
        raise RuntimeError(
            f"{payer_address}'s entry at block {block_number}/{tx_index} is "
            f"{target.tx_sid}, not {tx_sid}, a position/tx_sid mismatch"
        )
    if target.net >= 0:
        raise ValueError(
            f"{payer_address}'s entry for {tx_sid} is not an outflow (net={target.net})"
        )
    total_outflow = -target.net

    if contribution > total_outflow:
        raise ValueError(
            f"contribution {contribution} exceeds {payer_address}'s "
            f"net spend {total_outflow} in {tx_sid}"
        )

    balances = running_balance(payer_address, entries)
    replay_start = find_replay_start(entries[:target_index], balances[:target_index])

    sources = attribute_outflow(entries, replay_start, target_index)

    ratio = Fraction(contribution, total_outflow)
    return [
        ScaledSource(source.tx_sid, source.partition_date, source.block_number,
                    source.tx_index, source.block_timestamp, source.amount * ratio)
        for source in sources
    ]


def trace_onward(
    entries: list[PassbookEntry],
    address: str,
    tx_sid: str,
    block_number: int,
    tx_index: int,
    contribution: Fraction,
) -> OnwardTrail:
    """Find where money we handed to `address` went next.

    entries is that address's passbook running past the deposit, usually
    to the query window's end, which is where tracing stops.

    contribution is how much of that deposit is the money being traced;
    the rest of it came from other payers in the same transaction. Since
    the address's queue holds the deposit as one lot, an outflow drawing
    on that lot takes our share of it in proportion, which is what each
    amount here is scaled by."""
    target_index = _locate(entries, block_number, tx_index)
    if target_index is None:
        raise RuntimeError(
            f"{address} has no passbook entry at block {block_number}/{tx_index}"
        )
    target = entries[target_index]

    if target.tx_sid != tx_sid:
        raise RuntimeError(
            f"{address}'s entry at block {block_number}/{tx_index} is "
            f"{target.tx_sid}, not {tx_sid}, a position/tx_sid mismatch"
        )
    if target.net <= 0:
        raise ValueError(
            f"{address}'s entry for {tx_sid} is not a deposit (net={target.net})"
        )
    if contribution > target.net:
        raise ValueError(
            f"contribution {contribution} exceeds {address}'s "
            f"net deposit {target.net} in {tx_sid}"
        )

    # The queue has to be rebuilt from a point where it was empty, or the
    # deposit's place in it, and so what gets spent first, would be guesswork.
    before = entries[:target_index]
    replay_start = find_replay_start(before, running_balance(address, before))

    ratio = Fraction(contribution, target.net)
    spent = [
        SpentPortion(outflow, taken * ratio)
        for outflow, taken in trace_lot_forward(entries, replay_start, tx_sid)
    ]
    return OnwardTrail(
        spent=spent,
        remaining=contribution - sum((portion.amount for portion in spent), Fraction(0)),
    )


def _locate(entries: list[PassbookEntry], block_number: int, tx_index: int) -> int | None:
    """Index of the entry at that position, None when there is none. A
    binary search, the passbook being sorted."""
    position = bisect_left(entries, (block_number, tx_index),
                           key=lambda entry: (entry.block_number, entry.tx_index))
    if position == len(entries):
        return None
    found = entries[position]
    return position if (found.block_number, found.tx_index) == (block_number, tx_index) else None


def main() -> None:
    """Usage:
      python -m backend.engine.hops ADDR TX_SID BLOCK TX_INDEX AMOUNT --upstream
          who funded that address's own spend in the transaction
      python -m backend.engine.hops ADDR TX_SID BLOCK TX_INDEX AMOUNT --onward \\
          --window-end 2009-01-15
          which of its later outflows spent the money it received there
    """
    parser = argparse.ArgumentParser(
        description="Follow one hop of a traced amount, up or down stream"
    )
    parser.add_argument("address", help="the counterparty whose passbook to replay")
    parser.add_argument("tx_sid", help="transaction sid, e.g. 0_abcdef...")
    parser.add_argument("block_number", type=int, help="block number of tx_sid")
    parser.add_argument("tx_index", type=int, help="tx_index of tx_sid within its block")
    parser.add_argument("amount", type=Fraction,
                        help="portion being traced, e.g. 3/2 or 5")
    parser.add_argument("--window-end", type=date.fromisoformat, default=None,
                        help="--onward only: replay no further than this date"
                             " (UTC, inclusive); defaults to the end of the data")
    parser.add_argument("--max-passbook-rows", type=int, default=100_000,
                        help="give up on a longer passbook"
                             " (default %(default)s)")
    parser.add_argument("--token", default=None, help="token_sid filter (multi-token chains)")
    direction = parser.add_mutually_exclusive_group(required=True)
    direction.add_argument("--upstream", action="store_true",
                           help="the amount was spent there: find what funded it")
    direction.add_argument("--onward", action="store_true",
                           help="the amount was received there: find where it went next")
    args = parser.parse_args()

    with db.connect(read_only=True) as conn:
        if args.upstream:
            _print_upstream(conn, args)
        else:
            _print_onward(conn, args)


def _print_upstream(conn: duckdb.DuckDBPyConnection, args: argparse.Namespace) -> None:
    entries = _bounded_passbook(conn, args, until_position=True)
    if entries is None:
        return

    sources = trace_spend(
        entries, args.address, args.tx_sid,
        args.block_number, args.tx_index, args.amount,
    )
    if not sources:
        print("No further sources (e.g. a mint) — terminal.")
        return
    print(f"{args.amount} of {args.address}'s spend in {args.tx_sid} came from:")
    for source in sources:
        print(f"  {source.amount} ({float(source.amount):.4f})  <- {source.tx_sid} "
              f"(block {source.block_number}/{source.tx_index}, {source.partition_date})")


def _bounded_passbook(
    conn: duckdb.DuckDBPyConnection, args: argparse.Namespace, until_position: bool
) -> list[PassbookEntry] | None:
    """The counterparty's passbook, bounded the way the direction needs:
    upstream stops at the traced transaction, onward runs past it to the
    window end. Prints why and returns None when the address is too busy."""
    entries = fetch_bounded_passbook(
        conn, args.address, args.max_passbook_rows, args.token,
        until_block=args.block_number if until_position else None,
        until_tx_index=args.tx_index if until_position else None,
        before_ts=None if until_position else window_end_bound(args.window_end),
    )
    if entries is None:
        print(f"{args.address} has more than {args.max_passbook_rows} passbook "
              f"entries — too busy to replay.")
    return entries


def _print_onward(conn: duckdb.DuckDBPyConnection, args: argparse.Namespace) -> None:
    entries = _bounded_passbook(conn, args, until_position=False)
    if entries is None:
        return

    trail = trace_onward(
        entries, args.address, args.tx_sid,
        args.block_number, args.tx_index, args.amount,
    )
    print(f"{args.amount} of what {args.address} received in {args.tx_sid} went:")
    for portion in trail.spent:
        outflow = portion.outflow
        print(f"  {portion.amount} ({float(portion.amount):.4f})  -> {outflow.tx_sid} "
              f"(block {outflow.block_number}/{outflow.tx_index}, "
              f"{utc_time(outflow.block_timestamp)})")
    print(f"  still held at the end: {trail.remaining} ({float(trail.remaining):.4f})")


if __name__ == "__main__":
    main()
