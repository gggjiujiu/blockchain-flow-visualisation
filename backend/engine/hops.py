"""One hop away, in either direction, from a passbook already in hand.

- Upstream: a payer put part of the money into a deposit we are
  explaining. Replay their passbook up to that transaction to find what
  funded their own spend.
- Downstream: we handed money to someone. Replay their passbook onward
  from that deposit to find which of their later outflows spent it, and
  how much of it is still sitting there.
- Either way the money being traced is usually only part of the
  counterparty's own spend or deposit, so every amount comes back scaled
  by that share.
- Neither function reads anything: the caller fetches the passbook, since
  only the caller knows how far it needs to run and what to do with a
  counterparty too busy to replay.
"""

import argparse
from bisect import bisect_left
from dataclasses import dataclass
from datetime import date
from fractions import Fraction

import duckdb

from backend import chains, db
from backend.engine.balance import cover_shortfalls, find_replay_start
from backend.engine import methods
from backend.engine.datasource import PassbookEntry, fetch_bounded_passbook
from backend.engine.queue_replay import (
    AttributedSource,
    Drain,
    attribute_outflow,
    trace_lot_forward,
)
from backend.timeutil import utc_time, window_end_bound


@dataclass(frozen=True)
class ScaledSource:
    """One funding source, scaled to the portion of a contribution being traced."""
    tx_sid: str
    partition_date: date
    block_number: int
    tx_index: int
    pair_index: int
    block_timestamp: int
    amount: Fraction


@dataclass(frozen=True)
class SpentPortion:
    """One outflow that spent part of the money being traced."""
    outflow: PassbookEntry
    amount: Fraction


@dataclass(frozen=True)
class DownstreamTrail:
    """Where traced money went after it arrived.

    spent: the outflows that took it, in passbook order.
    remaining: what none of them touched, still held at the end of the
    passbook given, which for outbound means the window's end."""
    spent: list[SpentPortion]
    remaining: Fraction


def _locate_spend(
    entries: list[PassbookEntry],
    payer_address: str,
    tx_sid: str,
    block_number: int,
    tx_index: int,
    pair_index: int,
) -> tuple[int, int]:
    """Where the traced outflow sits in the passbook and how big it was.

    entries must end at the transfer being traced, which is what a fetch
    bounded by its position gives. Anything later has no business in the
    replay anyway, money that arrived after a spend cannot have funded it.
    The pair belongs in the position because one transaction can hold
    several of the payer's transfers, and they are spent one by one."""
    if not entries:
        raise RuntimeError(
            f"{payer_address} has no passbook entry at or before "
            f"block {block_number}/{tx_index} pair {pair_index}"
        )
    target_index = len(entries) - 1
    target = entries[target_index]

    if (target.block_number, target.tx_index,
            target.pair_index) != (block_number, tx_index, pair_index):
        raise RuntimeError(
            f"{payer_address}'s passbook ends at block "
            f"{target.block_number}/{target.tx_index} pair {target.pair_index}, "
            f"not at the traced block {block_number}/{tx_index} pair "
            f"{pair_index}, a position mismatch"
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
    return target_index, -target.net


def attribute_payer_spend(
    entries: list[PassbookEntry],
    payer_address: str,
    tx_sid: str,
    block_number: int,
    tx_index: int,
    pair_index: int,
    drain: Drain,
) -> tuple[list[AttributedSource], int]:
    """Find who funded payer_address's whole net spend in the transfer at
    (block_number, tx_index, pair_index), and how big that spend was.

    Nothing here depends on how much of the spend is being traced, so one
    answer serves every explained event that leads back to this transfer.
    Cutting it down to a portion is scale_sources."""
    target_index, total_outflow = _locate_spend(
        entries, payer_address, tx_sid, block_number, tx_index, pair_index
    )
    replay_start = find_replay_start(payer_address, entries, end=target_index)
    return attribute_outflow(entries, replay_start, target_index, drain), total_outflow


def _check_contribution(
    contribution: Fraction, total_outflow: int, payer_address: str, tx_sid: str
) -> None:
    if contribution > total_outflow:
        raise ValueError(
            f"contribution {contribution} exceeds {payer_address}'s "
            f"net spend {total_outflow} in {tx_sid}"
        )


def scale_sources(
    sources: list[AttributedSource],
    payer_address: str,
    tx_sid: str,
    contribution: Fraction,
    total_outflow: int,
) -> list[ScaledSource]:
    """Cut a payer's funding down to the portion that reached the deposit
    being explained. Money carries no mark, so every source shrinks by the
    same ratio."""
    _check_contribution(contribution, total_outflow, payer_address, tx_sid)
    ratio = Fraction(contribution, total_outflow)
    return [
        ScaledSource(source.tx_sid, source.partition_date, source.block_number,
                     source.tx_index, source.pair_index, source.block_timestamp,
                     source.amount * ratio)
        for source in sources
    ]


def trace_upstream(
    entries: list[PassbookEntry],
    payer_address: str,
    tx_sid: str,
    block_number: int,
    tx_index: int,
    pair_index: int,
    contribution: Fraction,
    drain: Drain,
) -> list[ScaledSource]:
    """Find who funded payer_address's own net spend in the transfer at
    (block_number, tx_index, pair_index), scaled to the portion
    (contribution) that actually funded the deposit being explained.

    A contribution larger than the spend is caught before the replay, so a
    caller asking the impossible is told that rather than whatever the
    passbook makes of it."""
    _, total_outflow = _locate_spend(
        entries, payer_address, tx_sid, block_number, tx_index, pair_index
    )
    _check_contribution(contribution, total_outflow, payer_address, tx_sid)
    sources, _ = attribute_payer_spend(
        entries, payer_address, tx_sid, block_number, tx_index, pair_index, drain
    )
    return scale_sources(sources, payer_address, tx_sid, contribution, total_outflow)


def attribute_recipient_deposit(
    entries: list[PassbookEntry],
    address: str,
    tx_sid: str,
    block_number: int,
    tx_index: int,
    pair_index: int,
    drain: Drain,
) -> tuple[list[tuple[PassbookEntry, int]], int]:
    """Find which of address's later outflows spent the deposit at
    (block_number, tx_index, pair_index), and how big that deposit was.

    Nothing here depends on how much of the deposit is being traced, so
    one answer serves every explained event that reaches this deposit.
    Cutting it down to a portion is scale_trail."""
    target_index = _locate(entries, block_number, tx_index, pair_index)
    if target_index is None:
        raise RuntimeError(
            f"{address} has no passbook entry at block "
            f"{block_number}/{tx_index} pair {pair_index}"
        )
    target = entries[target_index]

    if target.tx_sid != tx_sid:
        raise RuntimeError(
            f"{address}'s entry at block {block_number}/{tx_index} pair "
            f"{pair_index} is {target.tx_sid}, not {tx_sid}, a position/tx_sid mismatch"
        )
    if target.net <= 0:
        raise ValueError(
            f"{address}'s entry for {tx_sid} is not a deposit (net={target.net})"
        )

    # The queue has to be rebuilt from a point where it was empty, or the
    # deposit's place in it, and so what gets spent first, would be guesswork.
    replay_start = find_replay_start(address, entries, end=target_index)
    taken = list(trace_lot_forward(
        entries, replay_start, tx_sid, target.pair_index, drain
    ))
    return taken, target.net


def scale_trail(
    taken: list[tuple[PassbookEntry, int]],
    address: str,
    tx_sid: str,
    contribution: Fraction,
    total_deposit: int,
) -> DownstreamTrail:
    """Cut a deposit's onward spending down to the portion being traced.
    Money carries no mark, so every outflow takes our share in proportion."""
    if contribution > total_deposit:
        raise ValueError(
            f"contribution {contribution} exceeds {address}'s "
            f"net deposit {total_deposit} in {tx_sid}"
        )
    ratio = Fraction(contribution, total_deposit)
    spent = [SpentPortion(outflow, amount * ratio) for outflow, amount in taken]
    return DownstreamTrail(
        spent=spent,
        remaining=contribution - sum((portion.amount for portion in spent), Fraction(0)),
    )


def trace_downstream(
    entries: list[PassbookEntry],
    address: str,
    tx_sid: str,
    block_number: int,
    tx_index: int,
    pair_index: int,
    contribution: Fraction,
    drain: Drain,
) -> DownstreamTrail:
    """Find where money we handed to `address` went next, scaled to the
    portion (contribution) being traced.

    entries is that address's passbook running past the deposit, usually
    to the query window's end, which is where tracing stops."""
    taken, total_deposit = attribute_recipient_deposit(
        entries, address, tx_sid, block_number, tx_index, pair_index, drain
    )
    return scale_trail(taken, address, tx_sid, contribution, total_deposit)


def _locate(
    entries: list[PassbookEntry], block_number: int, tx_index: int, pair_index: int
) -> int | None:
    """Index of the entry at that position, None when there is none. A
    binary search, the passbook being sorted."""
    wanted = (block_number, tx_index, pair_index)
    position = bisect_left(
        entries, wanted,
        key=lambda entry: (entry.block_number, entry.tx_index, entry.pair_index),
    )
    if position == len(entries):
        return None
    found = entries[position]
    return position if (found.block_number, found.tx_index,
                        found.pair_index) == wanted else None


def main() -> None:
    """Usage:
      python -m backend.engine.hops ADDR TX_SID BLOCK TX_INDEX AMOUNT \\
          --chain bitcoin --method fifo --upstream
          who funded that address's own spend in that transfer
      python -m backend.engine.hops ADDR TX_SID BLOCK TX_INDEX AMOUNT \\
          --chain bitcoin --method fifo --downstream --window-end 2009-01-15
          which of its later outflows spent the money it received there

    Add --pair when the transaction holds several transfers; the passbook
    printout has the number.
    """
    parser = argparse.ArgumentParser(
        description="Follow one hop of a traced amount, up or down stream"
    )
    parser.add_argument("address", help="the counterparty whose passbook to replay")
    parser.add_argument("tx_sid", help="transaction sid, e.g. 0_abcdef...")
    parser.add_argument("block_number", type=int, help="block number of tx_sid")
    parser.add_argument("tx_index", type=int, help="tx_index of tx_sid within its block")
    parser.add_argument("--pair", type=int, default=0,
                        help="which transfer of the transaction, 0 on a netted chain"
                             " (default %(default)s)")
    parser.add_argument("amount", type=Fraction,
                        help="portion being traced, e.g. 3/2 or 5")
    parser.add_argument("--window-end", type=date.fromisoformat, default=None,
                        help="--downstream only: replay no further than this date"
                             " (UTC, inclusive); defaults to the end of the data")
    parser.add_argument("--max-passbook-rows", type=int, default=100_000,
                        help="give up on a longer passbook"
                             " (default %(default)s)")
    parser.add_argument("--chain", required=True, help="chain id, e.g. bitcoin")
    parser.add_argument("--token", default=None, help="token_sid filter (multi-token chains)")
    parser.add_argument("--method", required=True, choices=methods.all_ids(),
                        help="which deposits a spend draws on")
    direction = parser.add_mutually_exclusive_group(required=True)
    direction.add_argument("--upstream", action="store_true",
                           help="the amount was spent there: find what funded it")
    direction.add_argument("--downstream", action="store_true",
                           help="the amount was received there: find where it went next")
    args = parser.parse_args()

    with db.connect(read_only=True) as conn:
        if args.upstream:
            _print_upstream(conn, args)
        else:
            _print_downstream(conn, args)


def _print_upstream(conn: duckdb.DuckDBPyConnection, args: argparse.Namespace) -> None:
    entries = _bounded_passbook(conn, args, until_position=True)
    if entries is None:
        return

    sources = trace_upstream(
        entries, args.address, args.tx_sid,
        args.block_number, args.tx_index, args.pair, args.amount,
        methods.get(args.method),
    )
    if not sources:
        # Covering leaves every spend with something behind it, so the only
        # way back is empty is a traced portion of zero.
        print("No further sources: the traced portion is zero.")
        return
    print(f"{args.amount} of {args.address}'s spend in {args.tx_sid} came from:")
    for source in sources:
        print(f"  {source.amount} ({float(source.amount):.4f})  <- {source.tx_sid} "
              f"(block {source.block_number}/{source.tx_index}, {source.partition_date})")


def _bounded_passbook(
    conn: duckdb.DuckDBPyConnection, args: argparse.Namespace, until_position: bool
) -> list[PassbookEntry] | None:
    """The counterparty's passbook, bounded the way the direction needs:
    upstream stops at the traced transaction, downstream runs past it to
    the window end. Shortfalls are covered as the engine covers them, so
    what this prints is what a query would replay. Prints why and returns
    None when the address is too busy."""
    entries = fetch_bounded_passbook(
        conn, chains.get(args.chain), args.address, args.max_passbook_rows, args.token,
        until_block=args.block_number if until_position else None,
        until_tx_index=args.tx_index if until_position else None,
        until_pair=args.pair if until_position else None,
        before_ts=None if until_position else window_end_bound(args.window_end),
    )
    if entries is None:
        print(f"{args.address} has more than {args.max_passbook_rows} passbook "
              f"entries, too busy to replay.")
        return None
    return cover_shortfalls(entries)


def _print_downstream(conn: duckdb.DuckDBPyConnection, args: argparse.Namespace) -> None:
    entries = _bounded_passbook(conn, args, until_position=False)
    if entries is None:
        return

    trail = trace_downstream(
        entries, args.address, args.tx_sid,
        args.block_number, args.tx_index, args.pair, args.amount,
        methods.get(args.method),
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
