"""One recursive hop upstream: given a payer who contributed part of the
money toward a deposit being traced, find that payer's own funding sources
for their contribution.

- The payer's own entry is looked up by position (block_number, tx_index,
  passed in by the caller), not by re-querying for it.
- The replay is bounded by slicing the passbook up to that position,
  avoiding wasted work on a long passbook.
- The contribution being traced may be only part of the payer's total
  net spend in that tx, so every funding source found is scaled down by
  contribution / total net spend.
- Two entry points, one hop: all the attribution logic lives in
  trace_spend, which takes the payer's passbook as an argument.
  trace_upstream is a thin wrapper that first fetches that passbook from
  the ledger and then calls trace_spend. Use trace_upstream when only
  the address and position are known; use trace_spend when the passbook
  is already in memory, sparing a repeat query.
"""

import argparse
from dataclasses import dataclass
from datetime import date
from fractions import Fraction

import duckdb

from backend import db
from backend.engine.balance import find_replay_start, running_balance
from backend.engine.datasource import PassbookEntry, fetch_passbook_until
from backend.engine.queue_replay import attribute_outflow


@dataclass(frozen=True)
class ScaledSource:
    """One funding source, scaled to the portion of a contribution being traced."""
    tx_sid: str
    partition_date: date
    block_number: int
    tx_index: int
    block_timestamp: int
    amount: Fraction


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


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Find who funded a payer's own net spend in a tx, "
                    "scaled to the traced contribution"
    )
    parser.add_argument("payer_address", help="the address whose funding sources to trace")
    parser.add_argument("tx_sid", help="transaction sid, e.g. 0_abcdef...")
    parser.add_argument("block_number", type=int, help="block number of tx_sid")
    parser.add_argument("tx_index", type=int, help="tx_index of tx_sid within its block")
    parser.add_argument("contribution", type=Fraction,
                        help="portion of the payer's net spend being traced, e.g. 3/2 or 5")
    parser.add_argument("--token", default=None, help="token_sid filter (multi-token chains)")
    args = parser.parse_args()

    with db.connect(read_only=True) as conn:
        sources = trace_upstream(
            conn, args.payer_address, args.tx_sid,
            args.block_number, args.tx_index, args.contribution, args.token,
        )

    if not sources:
        print("No further sources (e.g. a mint) — terminal.")
        return
    print(f"{args.contribution} of {args.payer_address}'s spend in {args.tx_sid}:")
    for source in sources:
        print(f"  {source.amount} ({float(source.amount):.4f})  <- {source.tx_sid} "
              f"(block {source.block_number}/{source.tx_index}, {source.partition_date})")


if __name__ == "__main__":
    main()
