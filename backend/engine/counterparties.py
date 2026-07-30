"""Look up a transaction's other participants and split an amount among
them, proportional to what each put in or took out of that transaction.

- Uses the passbook entry's partition_date to locate the day's raw
  token_transfer parquet directly and nets rows per address within this
  one transaction, using the same ownership/netting rule as ledger
  building (backend/ledger/build.py) — just scoped to one tx instead of
  one address's whole history.
- One split rule serves both directions, always over the money the
  payers put in:

      share = amount × (the other address's net) ÷ (total net paid in)

  attribute_deposit fixes the recipient and asks which payers funded it;
  attribute_spend fixes the payer and asks which recipients it reached.
  Reading the same table either way gives one edge the same amount.
- The seed address is excluded from both (its own contribution was
  already netted out when its ledger row was built).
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
    the transaction's other net payers, proportional to each one's net
    spend. Returns [] when there are no other net payers (e.g. a mint).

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

    total_paid_in = sum(payers.values())
    return [
        (address, Fraction(amount * paid, total_paid_in))
        for address, paid in payers.items()
    ]


def attribute_spend(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    seed_address: str,
    tx_sid: str,
    partition_date: date,
    amount: int | Fraction,
) -> list[tuple[str, Fraction]]:
    """Split `amount` (part of the seed address's net spend in this tx)
    among the transaction's recipients, proportional to each one's net
    receipt. Returns [] when nobody else received anything, which on
    Bitcoin means the whole spend was the fee.

    The shares add up to a little less than `amount` when the transaction
    paid a fee: that part reached no address, so it has no edge."""
    nets = net_tx_rows(conn, chain, partition_date, tx_sid)

    spend = -nets.get(seed_address, 0)
    if amount > spend:
        raise ValueError(
            f"amount {amount} exceeds {seed_address}'s net spend "
            f"{spend} in {tx_sid} — caller passed a wrong amount"
        )

    recipients = {
        address: net for address, net in nets.items()
        if address != seed_address and net > 0
    }
    if not recipients:
        return []

    total_paid_in = sum(-net for net in nets.values() if net < 0)
    return [
        (address, Fraction(amount * received, total_paid_in))
        for address, received in recipients.items()
    ]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Split an amount among a transaction's other participants: "
                    "who funded a deposit, or where a spend went"
    )
    parser.add_argument("chain", help="chain id, e.g. bitcoin")
    parser.add_argument("seed_address", help="the address whose deposit or spend is explained")
    parser.add_argument("tx_sid", help="transaction sid, e.g. 0_abcdef...")
    parser.add_argument("partition_date", type=date.fromisoformat, help="e.g. 2009-01-12")
    parser.add_argument("amount", type=int, help="amount to split, in the chain's smallest unit")
    direction = parser.add_mutually_exclusive_group(required=True)
    direction.add_argument("--receive", action="store_true",
                           help="the amount is a deposit: split it among its payers")
    direction.add_argument("--spend", action="store_true",
                           help="the amount is a spend: split it among its recipients")
    args = parser.parse_args()

    chain = chains.get(args.chain)
    split = attribute_spend if args.spend else attribute_deposit
    with db.connect(read_only=True) as conn:
        breakdown = split(
            conn, chain, args.seed_address, args.tx_sid, args.partition_date, args.amount
        )

    if not breakdown:
        print("No other recipients: the whole spend was the fee." if args.spend
              else "No other net payers (e.g. a mint) — terminal.")
        return
    where = f"in {args.tx_sid} ({args.partition_date})"
    print(f"{args.amount} spent by {args.seed_address} {where} reached:" if args.spend
          else f"{args.amount} received by {args.seed_address} {where} came from:")
    for address, share in breakdown:
        print(f"  {address}: {share} = {float(share):.4f}")
    if args.spend:
        drawn = sum(share for _, share in breakdown)
        print(f"  edges total {float(drawn):.4f}; the fee is the {float(args.amount - drawn):.4f} "
              f"that reached nobody")


if __name__ == "__main__":
    main()
