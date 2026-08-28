"""Thin data-access layer between the attribution engine and storage.

- The engine never issues SQL; it asks this module for data ("give me an
  address's passbook", later "give me a transaction's details").
- Swapping the storage backend means changing this module only.
- Amounts leave here as Python ints (converted from the VARCHAR column);
  everything downstream computes with ints.
"""

import argparse
from dataclasses import dataclass
from datetime import date

import duckdb

from backend import chains, db
from backend.chains import ChainInfo
from backend.timeutil import midnight_utc, utc_day


@dataclass(frozen=True)
class PassbookEntry:
    """One passbook line: what the address moved in one transfer.

    On a netted chain a transaction is one line and pair_index is 0;
    elsewhere a transaction can hold several transfers, and pair_index
    says which one this is. (block_number, tx_index, pair_index) is the
    order a passbook is read in."""
    block_number: int
    tx_index: int
    pair_index: int
    tx_sid: str
    net: int
    block_timestamp: int
    partition_date: date


def has_entries(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    address_sid: str,
    token_sid: str | None = None,
) -> bool:
    """Whether this address has any passbook history at all, optionally
    narrowed to one token.

    A query about an address or token with nothing on record has no reason
    to trace or to look up token metadata, so this is worth asking before
    either. Cheap either way: it only asks whether one row exists, not how
    many."""
    return conn.execute(f"""
        SELECT EXISTS (
            SELECT 1 FROM {chain.ledger_table}
            WHERE address_sid = ?
              AND token_sid = COALESCE(?, token_sid)
        )
    """, [address_sid, token_sid]).fetchall()[0][0]


def fetch_passbook(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    address_sid: str,
    token_sid: str | None = None,
    before_ts: int | None = None,
) -> list[PassbookEntry]:
    """The address's history, sorted by (block, tx order).
    token_sid narrows to one token (needed on multi-token chains).
    before_ts (exclusive) leaves out entries at or after that timestamp,
    e.g. a query window's end, since inbound tracing never needs anything
    beyond it."""
    rows = conn.execute(f"""
        SELECT block_number, tx_index, pair_index, tx_sid, net_amount,
               block_timestamp, partition_date
        FROM {chain.ledger_table}
        WHERE address_sid = ?
          AND token_sid = COALESCE(?, token_sid)
          AND (? IS NULL OR block_timestamp < ?)
        ORDER BY block_number, tx_index, pair_index
    """, [address_sid, token_sid, before_ts, before_ts]).fetchall()

    return _to_entries(rows)


def fetch_passbook_until(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    address_sid: str,
    until_block: int,
    until_tx_index: int,
    until_pair: int,
    token_sid: str | None = None,
) -> list[PassbookEntry]:
    """The address's history up to and including that position.

    The position takes the pair as well, since a transaction can move the
    same token to the same address several times and only the pair tells
    those rows apart."""
    rows = conn.execute(f"""
        SELECT block_number, tx_index, pair_index, tx_sid, net_amount,
               block_timestamp, partition_date
        FROM {chain.ledger_table}
        WHERE address_sid = ?
          AND token_sid = COALESCE(?, token_sid)
          AND (block_number, tx_index, pair_index) <= (?, ?, ?)
        ORDER BY block_number, tx_index, pair_index
    """, [address_sid, token_sid, until_block, until_tx_index, until_pair]).fetchall()

    return _to_entries(rows)


def fetch_bounded_passbook(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    address_sid: str,
    max_rows: int,
    token_sid: str | None = None,
    until_block: int | None = None,
    until_tx_index: int | None = None,
    until_pair: int | None = None,
    before_ts: int | None = None,
) -> list[PassbookEntry] | None:
    """A counterparty's passbook, or None when it holds more than max_rows
    entries within the bounds given.

    Two bounds are available and one of them has to be given. until_block
    with until_tx_index and until_pair stops at a position, which is what
    tracing a payer's own funding needs; before_ts (exclusive) stops at a
    time, which is what following money forward to the window end needs.

    Reads at most max_rows + 1 rows, so turning down a high-traffic address
    costs no more than reading an ordinary one, however many years of
    history sits behind it. The cap is also why the query is unsorted: an
    ORDER BY would read the whole range before cutting it down. Anything
    under the cap is the complete slice, so it is sorted here instead."""
    position = (until_block, until_tx_index, until_pair)
    if None in position and any(part is not None for part in position):
        raise ValueError(
            "until_block, until_tx_index and until_pair must be given together"
        )
    # max_rows caps the cost, not the meaning: without a bound the read runs
    # to the end of the passbook, and following money forward would then
    # silently count spends from past the window's end.
    if until_block is None and before_ts is None:
        raise ValueError("give a position bound or a time bound")

    rows = conn.execute(f"""
        SELECT block_number, tx_index, pair_index, tx_sid, net_amount,
               block_timestamp, partition_date
        FROM {chain.ledger_table}
        WHERE address_sid = ?
          AND token_sid = COALESCE(?, token_sid)
          AND (? IS NULL OR (block_number, tx_index, pair_index) <= (?, ?, ?))
          AND (? IS NULL OR block_timestamp < ?)
        LIMIT ?
    """, [address_sid, token_sid,
          until_block, until_block, until_tx_index, until_pair,
          before_ts, before_ts,
          max_rows + 1]).fetchall()

    if len(rows) > max_rows:
        return None
    entries = _to_entries(rows)
    entries.sort(key=lambda e: (e.block_number, e.tx_index, e.pair_index))
    return entries


def _to_entries(rows: list[tuple]) -> list[PassbookEntry]:
    return [
        PassbookEntry(
            block_number=block_number,
            tx_index=tx_index,
            pair_index=pair_index,
            tx_sid=tx_sid,
            net=int(net_amount),
            block_timestamp=block_timestamp,
            partition_date=partition_date,
        )
        for block_number, tx_index, pair_index, tx_sid, net_amount,
            block_timestamp, partition_date in rows
    ]


def print_passbook(address_sid: str, entries: list[PassbookEntry]) -> None:
    print(f"Passbook for {address_sid}: {len(entries)} entries")
    if not entries:
        return
    # As wide as the token needs: a token with 18 decimals runs to 20-odd
    # digits, and the odd one to 78.
    net_width = max(len(str(e.net)) for e in entries)
    print(f"{'date':<12} {'block':>7} {'tx#':>4} {'pair':>5} {'net':>{net_width}}  "
          f"{'partition':<12}  tx_sid")
    for e in entries:
        print(f"{utc_day(e.block_timestamp):<12} {e.block_number:>7} {e.tx_index:>4} "
              f"{e.pair_index:>5} {e.net:>{net_width}}  "
              f"{e.partition_date.isoformat():<12}  {e.tx_sid}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Print an address's passbook")
    parser.add_argument("address", help="address_sid as stored in the ledger")
    parser.add_argument("--chain", required=True, help="chain id, e.g. bitcoin")
    parser.add_argument("--token", default=None, help="token_sid filter (multi-token chains)")
    parser.add_argument("--before", type=date.fromisoformat, default=None,
                        help="fetch_passbook: exclude entries at or after this date (UTC, YYYY-MM-DD)")
    parser.add_argument("--until-block", type=int, default=None,
                        help="use fetch_passbook_until instead; pair with --until-tx-index")
    parser.add_argument("--until-tx-index", type=int, default=None,
                        help="paired with --until-block")
    parser.add_argument("--until-pair", type=int, default=0,
                        help="which transfer of that transaction to stop at,"
                             " 0 on a netted chain (default %(default)s)")
    args = parser.parse_args()

    before_ts = midnight_utc(args.before) if args.before is not None else None
    chain = chains.get(args.chain)

    if args.until_block is not None or args.until_tx_index is not None:
        if args.until_block is None or args.until_tx_index is None:
            parser.error("--until-block and --until-tx-index must be given together")
        if before_ts is not None:
            parser.error("--before cannot be combined with --until-block/--until-tx-index")
        with db.connect(read_only=True) as conn:
            entries = fetch_passbook_until(
                conn, chain, args.address, args.until_block, args.until_tx_index,
                args.until_pair, token_sid=args.token,
            )
    else:
        with db.connect(read_only=True) as conn:
            entries = fetch_passbook(conn, chain, args.address, args.token, before_ts)

    print_passbook(args.address, entries)


if __name__ == "__main__":
    main()
