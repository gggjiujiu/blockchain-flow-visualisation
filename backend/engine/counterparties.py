"""Look up a transaction's other participants and split a deposit amount
among them proportionally to their net contribution to that transaction.

- Uses the passbook entry's partition_date to locate the day's raw
  token_transfer parquet directly and nets rows per address within this
  one transaction, using the same ownership/netting rule as ledger
  building (backend/ledger/build.py) — just scoped to one tx instead of
  one address's whole history.
- The seed address is excluded (its own contribution was already netted
  out when its ledger row was built). Of the rest, only addresses with a
  net negative position (real net payers) count; a net receiver within
  the same tx isn't a source.
- Shares are exact Fractions; no rounding happens here.
"""

import argparse
from datetime import date
from fractions import Fraction

import duckdb

from backend import chains, db
from backend.chains import ChainInfo
from backend.partitions import parquet_path


def net_tx_rows(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    partition_date: date,
    tx_sid: str,
) -> dict[str, int]:
    """Net amount per address within one transaction (sign preserved),
    using the same ownership rule as ledger building."""
    path = parquet_path(chain, partition_date, "token_transfer")

    rows = conn.execute(f"""
        SELECT
            CASE WHEN category IN ('withdrawal', 'burn')
                 THEN spender_address_sid
                 ELSE receiver_address_sid END AS address_sid,
            amount,
            category IN ('withdrawal', 'burn') AS is_outflow
        FROM read_parquet('{path}')
        WHERE tx_sid = ?
    """, [tx_sid]).fetchall()

    nets: dict[str, int] = {}
    for address_sid, amount, is_outflow in rows:
        if address_sid is None:
            raise RuntimeError(f"{tx_sid}: owner address is NULL; unexpected upstream data")
        value = -int(amount) if is_outflow else int(amount)
        nets[address_sid] = nets.get(address_sid, 0) + value
    return nets


def attribute_deposit(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    seed_address: str,
    tx_sid: str,
    partition_date: date,
    amount: int | Fraction,
) -> list[tuple[str, Fraction]]:
    """Split `amount` (part of the seed address's deposit in this tx) among
    the transaction's other net payers, proportional to their contribution.
    Returns [] when there are no other net payers (e.g. a mint).

    amount is a plain int for a direct call; a recursive hop further up
    the chain passes the Fraction scaled by an earlier proportional split."""
    nets = net_tx_rows(conn, chain, partition_date, tx_sid)

    seed_net = nets.get(seed_address, 0)
    if amount > seed_net:
        raise ValueError(
            f"amount {amount} exceeds {seed_address}'s net deposit "
            f"{seed_net} in {tx_sid} — caller passed a wrong amount"
        )

    payers = {
        address: -net for address, net in nets.items()
        if address != seed_address and net < 0
    }
    if not payers:
        return []

    total = sum(payers.values())
    return [
        (address, Fraction(amount * contribution, total))
        for address, contribution in payers.items()
    ]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Split a deposit amount among a transaction's other net payers"
    )
    parser.add_argument("chain", help="chain id, e.g. bitcoin")
    parser.add_argument("seed_address", help="the address whose deposit is being explained")
    parser.add_argument("tx_sid", help="transaction sid, e.g. 0_abcdef...")
    parser.add_argument("partition_date", type=date.fromisoformat, help="e.g. 2009-01-12")
    parser.add_argument("amount", type=int, help="amount (of the deposit) to split")
    args = parser.parse_args()

    chain = chains.get(args.chain)
    with db.connect(read_only=True) as conn:
        breakdown = attribute_deposit(
            conn, chain, args.seed_address, args.tx_sid, args.partition_date, args.amount
        )

    if not breakdown:
        print("No other net payers (e.g. a mint) — terminal.")
        return
    print(f"{args.amount} from {args.tx_sid} ({args.partition_date}), excluding {args.seed_address}:")
    for address, share in breakdown:
        print(f"  {address}: {share} = {float(share):.4f}")


if __name__ == "__main__":
    main()
