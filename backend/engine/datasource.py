"""Thin data-access layer between the attribution engine and storage.

- The engine never issues SQL; it asks this module for data ("give me an
  address's passbook", later "give me a transaction's details").
- Swapping the storage backend means changing this module only.
- Amounts leave here as Python ints (converted from the VARCHAR column);
  everything downstream computes with ints.
"""

import argparse
from dataclasses import dataclass
from datetime import date, datetime, timezone

import duckdb

from backend import chains, db
from backend.chains import ChainInfo


@dataclass(frozen=True)
class PassbookEntry:
    """One passbook line: the address's net amount in one transaction."""
    block_number: int
    tx_index: int
    tx_sid: str
    net: int
    block_timestamp: int
    partition_date: date


def fetch_passbook(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    address_sid: str,
    token_sid: str | None = None,
    before_ts: int | None = None,
) -> list[PassbookEntry]:
    """The address's history, sorted by (block, tx order).
    token_sid narrows to one token (needed on multi-token chains).
    before_ts (exclusive) leaves out entries at or after that timestamp —
    e.g. a query window's end, since inbound tracing never needs anything
    beyond it."""
    rows = conn.execute(f"""
        SELECT block_number, tx_index, tx_sid, net_amount,
               block_timestamp, partition_date
        FROM {chain.id}.ledger
        WHERE address_sid = ?
          AND token_sid = COALESCE(?, token_sid)
          AND (? IS NULL OR block_timestamp < ?)
        ORDER BY block_number, tx_index
    """, [address_sid, token_sid, before_ts, before_ts]).fetchall()

    return [
        PassbookEntry(
            block_number=block_number,
            tx_index=tx_index,
            tx_sid=tx_sid,
            net=int(net_amount),
            block_timestamp=block_timestamp,
            partition_date=partition_date,
        )
        for block_number, tx_index, tx_sid, net_amount, block_timestamp, partition_date in rows
    ]


def fetch_passbook_until(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    address_sid: str,
    until_block: int,
    until_tx_index: int,
    token_sid: str | None = None,
) -> list[PassbookEntry]:
    """The address's history up to and including the entry at
    (until_block, until_tx_index). That entry is always the last one
    returned, since rows are sorted ascending by (block_number, tx_index).

    - Unlike fetch_passbook, this never fetches anything past that position.
    - Used when recursing into a payer to explain their own net spend in a
      specific past transaction.
    - The position is already known from wherever that transaction was
      first discovered. Every participant's ledger row for one
      transaction shares the same block_number/tx_index."""
    rows = conn.execute(f"""
        SELECT block_number, tx_index, tx_sid, net_amount,
               block_timestamp, partition_date
        FROM {chain.id}.ledger
        WHERE address_sid = ?
          AND token_sid = COALESCE(?, token_sid)
          AND (block_number, tx_index) <= (?, ?)
        ORDER BY block_number, tx_index
    """, [address_sid, token_sid, until_block, until_tx_index]).fetchall()

    return [
        PassbookEntry(
            block_number=block_number,
            tx_index=tx_index,
            tx_sid=tx_sid,
            net=int(net_amount),
            block_timestamp=block_timestamp,
            partition_date=partition_date,
        )
        for block_number, tx_index, tx_sid, net_amount, block_timestamp, partition_date in rows
    ]


def print_passbook(address_sid: str, entries: list[PassbookEntry]) -> None:
    print(f"Passbook for {address_sid}: {len(entries)} entries")
    if not entries:
        return
    print(f"{'date':<12} {'block':>7} {'tx#':>4} {'net':>16}  tx_sid")
    for e in entries:
        day = datetime.fromtimestamp(e.block_timestamp, tz=timezone.utc).date()
        print(f"{day.isoformat():<12} {e.block_number:>7} {e.tx_index:>4} {e.net:>16}  {e.tx_sid}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Print an address's passbook")
    parser.add_argument("chain", help="chain id, e.g. bitcoin")
    parser.add_argument("address", help="address_sid as stored in the ledger")
    parser.add_argument("--token", default=None, help="token_sid filter (multi-token chains)")
    args = parser.parse_args()

    chain = chains.get(args.chain)
    with db.connect(read_only=True) as conn:
        print_passbook(args.address, fetch_passbook(conn, chain, args.address, args.token))


if __name__ == "__main__":
    main()
