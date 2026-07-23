"""End-to-end walkthrough of the attribution engine, from reading a
passbook through the current recursive-hop step, against real loaded
BTC data.

Seed: 0_nonstandard090fd7aaa38ade37b0fd2ddb86d40835439ff46b, which has a
genuine outflow in the loaded (Jan 2009) data, funded by two earlier
deposits (a real FIFO-with-two-lots case, unlike a single-lot mint).

Run: python -m backend.engine.walkthrough
"""

from backend import chains, db
from backend.engine.balance import find_replay_start, running_balance
from backend.engine.counterparties import attribute_deposit
from backend.engine.datasource import fetch_passbook, print_passbook
from backend.engine.hops import trace_upstream
from backend.engine.queue_replay import attribute_outflow

CHAIN = chains.get("bitcoin")
SEED = "0_nonstandard090fd7aaa38ade37b0fd2ddb86d40835439ff46b"
OUTFLOW_TX = "0_6b0f8a73a56c04b519f1883e8aafda643ba61a30bd1439969df21bea5f4e27e2"


def section(title: str) -> None:
    print(f"\n=== {title} ===")


def main() -> None:
    with db.connect(read_only=True) as conn:
        section("1. Seed's passbook")
        entries = fetch_passbook(conn, CHAIN, SEED)
        print_passbook(SEED, entries)

        target_index = next(
            i for i, e in enumerate(entries) if e.tx_sid == OUTFLOW_TX
        )
        print(f"target_index (the outflow to explain) = entry {target_index}")

        section("2. Running balance / zero point")
        balances = running_balance(SEED, entries)
        replay_start = find_replay_start(
            entries[:target_index], balances[:target_index]
        )
        print(f"replay_start = entry {replay_start}")

        section("3. FIFO-attribute the outflow to its funding deposits")
        sources = attribute_outflow(entries, replay_start, target_index)
        for s in sources:
            print(f"  {s.amount:>12} <- {s.tx_sid} "
                  f"(block {s.block_number}/{s.tx_index}, {s.partition_date})")

        section("4. Open each funding source: who paid?")
        for s in sources:
            payers = attribute_deposit(conn, CHAIN, SEED, s.tx_sid, s.partition_date, s.amount)
            if not payers:
                print(f"  {s.tx_sid}: no other payers -> mint, terminal")
                continue
            for address, share in payers:
                print(f"  {s.tx_sid}: {address} contributed {share} ({float(share):.4f})")

            section(f"5. Recurse into each payer's own funding for {s.tx_sid}")
            for address, share in payers:
                scaled = trace_upstream(
                    conn, CHAIN, address, s.tx_sid,
                    s.block_number, s.tx_index, share,
                )
                if not scaled:
                    print(f"  {address}: no further sources (mint) -> terminal")
                else:
                    for scaled_source in scaled:
                        print(f"  {address} <- {str(scaled_source.amount):>12} "
                              f"({float(scaled_source.amount):.4f}) from {scaled_source.tx_sid} "
                              f"(block {scaled_source.block_number}/{scaled_source.tx_index}, "
                              f"{scaled_source.partition_date})")
            print("----- next -----")


if __name__ == "__main__":
    main()
