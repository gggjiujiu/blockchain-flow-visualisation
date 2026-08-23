"""Who was on the other side of a deposit or a spend.

attribute_deposit fixes the recipient and asks who funded it;
attribute_spend fixes the payer and asks who received it. Both open the
day's raw token_transfer parquet, which the passbook entry's
partition_date points at.

How the answer is found depends on the chain, because the data says
different things:

- A netted chain (Bitcoin) records inputs and outputs with no link
  between them, so the answer can only be a proportional split:

      share = amount × (the other address's net) ÷ (total net paid in)

  Reading the same transaction either way gives one edge the same amount.
  The seed address is left out, its own contribution having been netted
  away when its ledger row was built.

- Elsewhere (Ethereum) a transfer is recorded as a pair of rows, one for
  the sender and one for the receiver, so the other side is a fact to
  read rather than a share to guess: exactly one counterparty, for the
  whole amount. A transfer with no sender's row is a mint and one with no
  receiver's row is a burn; both come back as no counterparty at all, and
  the caller draws the terminal node.

Amounts are exact Fractions; no rounding happens here.
"""

import argparse
from dataclasses import dataclass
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


@dataclass(frozen=True)
class TransferHalf:
    """One side of a transfer as upstream records it: the row that took the
    money out of an address, or the row that put it into one."""
    category: str
    address: str
    amount: int


def transfer_halves(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    partition_date: date,
    tx_sid: str,
    pair_index: int,
    token_sid: str | None,
) -> tuple[TransferHalf | None, TransferHalf | None]:
    """The two halves of one transfer: what left the sender, and what
    reached the receiver. A mint has no sender's half and a burn has no
    receiver's half.

    The token has to be named. Its transfers are numbered by a counter of
    their own, so one transaction can hold a native transfer and a token
    transfer that share a pair, and asking by pair alone would answer with
    the wrong one."""
    if token_sid is None:
        raise ValueError(
            f"opening one transfer of {tx_sid} needs the token named: pairs "
            f"of different tokens collide inside a transaction"
        )
    path = parquet_path(chain, partition_date, "token_transfer")

    rows = conn.execute(f"""
        SELECT category,
               CASE WHEN category IN ('withdrawal', 'burn')
                    THEN spender_address_sid
                    ELSE receiver_address_sid END AS address_sid,
               amount
        FROM read_parquet('{path}')
        WHERE tx_sid = ? AND token_sid = ? AND transfer_index // 2 = ?
    """, [tx_sid, token_sid, pair_index]).fetchall()

    halves: dict[bool, TransferHalf] = {}
    for category, address_sid, amount in rows:
        outgoing = category in ("withdrawal", "burn")
        if outgoing in halves:
            raise RuntimeError(
                f"{tx_sid} pair {pair_index}: two rows on the same side of "
                f"one transfer; unexpected upstream data"
            )
        halves[outgoing] = TransferHalf(category, address_sid, int(amount))
    return halves.get(True), halves.get(False)


@dataclass(frozen=True)
class Split:
    """How the money in one transfer divides among the addresses on the
    other side of it, and how much the seed had there to divide.

    shares are fractions of the whole rather than amounts, so one lookup
    answers for any portion of the transfer anyone cares to trace. On a
    netted chain a spend's shares add up to a little less than one, the
    missing part being the fee, which reached no address."""
    shares: list[tuple[str, Fraction]]
    whole: int


def take(split: Split, amount: int | Fraction) -> list[tuple[str, Fraction]]:
    """The part of a split that `amount` of the whole accounts for."""
    if amount > split.whole:
        raise ValueError(
            f"amount {amount} exceeds the {split.whole} there was to divide "
            f"— caller passed a wrong amount"
        )
    return [(address, share * amount) for address, share in split.shares]


def read_payer(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    seed_address: str,
    tx_sid: str,
    pair_index: int,
    partition_date: date,
    token_sid: str | None,
) -> Split:
    """The one address that paid this transfer, with no shares when the
    transfer minted the money and no address is behind it."""
    sender, receiver = transfer_halves(
        conn, chain, partition_date, tx_sid, pair_index, token_sid
    )
    if receiver is None:
        raise RuntimeError(
            f"{tx_sid} pair {pair_index}: no deposit row, so nothing was "
            f"received there; the caller has the wrong transfer"
        )
    if receiver.address != seed_address:
        raise RuntimeError(
            f"{tx_sid} pair {pair_index} was received by {receiver.address}, "
            f"not {seed_address}; the caller has the wrong transfer"
        )

    if sender is None:
        if receiver.category != "mint":
            raise RuntimeError(
                f"{tx_sid} pair {pair_index}: no withdrawal row, but the "
                f"deposit says {receiver.category}, not mint; unexpected "
                f"upstream data"
            )
        return Split([], receiver.amount)
    return Split([(sender.address, Fraction(1))], receiver.amount)


def read_recipient(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    seed_address: str,
    tx_sid: str,
    pair_index: int,
    partition_date: date,
    token_sid: str | None,
) -> Split:
    """The one address that received this transfer, with no shares when
    the transfer burned the money and no address is in front of it."""
    sender, receiver = transfer_halves(
        conn, chain, partition_date, tx_sid, pair_index, token_sid
    )
    if sender is None:
        raise RuntimeError(
            f"{tx_sid} pair {pair_index}: no withdrawal row, so nothing was "
            f"spent there; the caller has the wrong transfer"
        )
    if sender.address != seed_address:
        raise RuntimeError(
            f"{tx_sid} pair {pair_index} was spent by {sender.address}, "
            f"not {seed_address}; the caller has the wrong transfer"
        )

    if receiver is None:
        if sender.category != "burn":
            raise RuntimeError(
                f"{tx_sid} pair {pair_index}: no deposit row, but the "
                f"withdrawal says {sender.category}, not burn; unexpected "
                f"upstream data"
            )
        return Split([], sender.amount)
    return Split([(receiver.address, Fraction(1))], sender.amount)


def attribute_deposit(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    seed_address: str,
    tx_sid: str,
    pair_index: int,
    partition_date: date,
    token_sid: str | None = None,
) -> Split:
    """Who funded what the seed address received here, and how much that
    was.

    On a netted chain the shares are a proportional split among the
    transaction's other net payers, and there are none when the money was
    minted. Elsewhere the one payer of that transfer paid all of it, and
    again there is nobody when it was a mint."""
    if not chain.netted:
        return read_payer(conn, chain, seed_address, tx_sid, pair_index,
                          partition_date, token_sid)

    nets = net_tx_rows(conn, chain, partition_date, tx_sid)
    seed_net = nets.get(seed_address, 0)
    payers = {
        address: -net for address, net in nets.items()
        if address != seed_address and net < 0
    }
    if not payers:
        return Split([], seed_net)

    total_paid_in = sum(payers.values())
    return Split(
        [(address, Fraction(paid, total_paid_in)) for address, paid in payers.items()],
        seed_net,
    )


def attribute_spend(
    conn: duckdb.DuckDBPyConnection,
    chain: ChainInfo,
    seed_address: str,
    tx_sid: str,
    pair_index: int,
    partition_date: date,
    token_sid: str | None = None,
) -> Split:
    """Where what the seed address spent here went, and how much that was.

    On a netted chain the shares are a proportional split among the
    transaction's recipients, and they add up to a little less than one
    when the transaction paid a fee: that part reached no address, so it
    has no edge. No shares means nobody else received anything, which on
    Bitcoin means the whole spend was the fee.

    Elsewhere the one recipient of that transfer received all of it, and
    no shares means the transfer burned the money."""
    if not chain.netted:
        return read_recipient(conn, chain, seed_address, tx_sid, pair_index,
                              partition_date, token_sid)

    nets = net_tx_rows(conn, chain, partition_date, tx_sid)
    spend = -nets.get(seed_address, 0)
    recipients = {
        address: net for address, net in nets.items()
        if address != seed_address and net > 0
    }
    if not recipients:
        return Split([], spend)

    total_paid_in = sum(-net for net in nets.values() if net < 0)
    return Split(
        [(address, Fraction(received, total_paid_in))
         for address, received in recipients.items()],
        spend,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Who was on the other side: who funded a deposit, "
                    "or where a spend went"
    )
    parser.add_argument("chain", help="chain id, e.g. bitcoin")
    parser.add_argument("seed_address", help="the address whose deposit or spend is explained")
    parser.add_argument("tx_sid", help="transaction sid, e.g. 0_abcdef...")
    parser.add_argument("partition_date", type=date.fromisoformat, help="e.g. 2009-01-12")
    parser.add_argument("amount", type=int, help="the amount explained, in the chain's smallest unit")
    parser.add_argument("--pair", type=int, default=0,
                        help="which transfer of the transaction, 0 on a netted"
                             " chain (default %(default)s)")
    parser.add_argument("--token", default=None,
                        help="token_sid; needed wherever a transaction can hold"
                             " transfers of several tokens")
    direction = parser.add_mutually_exclusive_group(required=True)
    direction.add_argument("--receive", action="store_true",
                           help="the amount is a deposit: split it among its payers")
    direction.add_argument("--spend", action="store_true",
                           help="the amount is a spend: split it among its recipients")
    args = parser.parse_args()

    chain = chains.get(args.chain)
    divide = attribute_spend if args.spend else attribute_deposit
    with db.connect(read_only=True) as conn:
        breakdown = take(
            divide(conn, chain, args.seed_address, args.tx_sid, args.pair,
                   args.partition_date, args.token),
            args.amount,
        )

    if not breakdown:
        print("Nobody received it: burned, or on a netted chain the whole "
              "spend was the fee." if args.spend
              else "Nobody paid it: minted, so this is where the money starts.")
        return
    where = f"in {args.tx_sid} ({args.partition_date})"
    print(f"{args.amount} spent by {args.seed_address} {where} reached:" if args.spend
          else f"{args.amount} received by {args.seed_address} {where} came from:")
    for address, share in breakdown:
        print(f"  {address}: {share} = {float(share):.4f}")
    if args.spend and chain.netted:
        drawn = sum(share for _, share in breakdown)
        print(f"  edges total {float(drawn):.4f}; the fee is the {float(args.amount - drawn):.4f} "
              f"that reached nobody")


if __name__ == "__main__":
    main()
