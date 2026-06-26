from decimal import Decimal
from datetime import date, datetime, timezone
from pathlib import Path

import duckdb

from config import DB_PATH
from aggregate_sankey import create_sankey


def get_bitcoin_outbound_transactions(
    starting_address: str,
    start_date: date,
    end_date: date,
    db_path: Path = DB_PATH,
) -> list[dict]:
    con = duckdb.connect(str(db_path))
    starting_address = starting_address.lower()
    start_ts = int(datetime(start_date.year, start_date.month, start_date.day, tzinfo=timezone.utc).timestamp())
    end_ts = int(datetime(end_date.year, end_date.month, end_date.day, 23, 59, 59, tzinfo=timezone.utc).timestamp())

    try:
        rows = con.execute(
            """
            WITH address_transactions AS (
                SELECT
                    tx_sid,
                    SUM(amount) AS address_input_amount
                FROM transfer_with_context
                WHERE spender_address_sid = ?
                    AND category = 'withdrawal'
                    AND timestamp BETWEEN ? AND ?
                GROUP BY tx_sid
            ),
            transaction_inputs AS (
                SELECT
                    a.tx_sid,
                    a.address_input_amount,
                    SUM(t.amount) AS total_input_amount
                FROM address_transactions a
                JOIN transfer_with_context t
                    ON a.tx_sid = t.tx_sid
                WHERE t.category = 'withdrawal'
                GROUP BY
                    a.tx_sid,
                    a.address_input_amount
            )
            SELECT
                i.tx_sid,
                i.address_input_amount,
                i.total_input_amount,
                o.receiver_address_sid,
                SUM(o.amount) AS target_output_amount,
                o.block_number,
                o.tx_index,
                o.timestamp
            FROM transaction_inputs i
            JOIN transfer_with_context o
                ON i.tx_sid = o.tx_sid
            WHERE o.category = 'deposit'
                AND o.receiver_address_sid IS NOT NULL
            GROUP BY
                i.tx_sid,
                i.address_input_amount,
                i.total_input_amount,
                o.receiver_address_sid,
                o.block_number,
                o.tx_index,
                o.timestamp
            """,
            [starting_address, start_ts, end_ts],
        ).fetchall()
    finally:
        con.close()

    transactions = []

    for (
        tx_sid,
        address_input_amount,
        total_input_amount,
        receiver_address_sid,
        target_output_amount,
        block_number,
        tx_index,
        timestamp,
    ) in rows:
        flow_amount = (
            Decimal(address_input_amount)
            / Decimal(total_input_amount)
            * Decimal(target_output_amount)
        )

        transactions.append(
            {
                "tx_sid": tx_sid,
                "address_input_amount": address_input_amount,
                "total_input_amount": total_input_amount,
                "receiver_address_sid": receiver_address_sid,
                "target_output_amount": target_output_amount,
                "flow_amount": flow_amount,
                "block_number": block_number,
                "tx_index": tx_index,
                "timestamp": timestamp,
            }
        )

    return transactions


def aggregate_bitcoin_outbound_flows(
    starting_address: str,
    transactions: list[dict],
) -> list[dict]:
    starting_address = starting_address.lower()

    flows_by_receiver: dict[str, dict] = {}

    for transaction in transactions:
        receiver_address_sid = transaction["receiver_address_sid"]
        transaction_order = (
            transaction["block_number"],
            transaction["tx_index"],
        )

        if receiver_address_sid not in flows_by_receiver:
            flows_by_receiver[receiver_address_sid] = {
                "flow_amount": Decimal(0),
                "earliest_order": transaction_order,
                "latest_order": transaction_order,
                "earliest_timestamp": transaction["timestamp"],
                "latest_timestamp": transaction["timestamp"],
                "tx_sids": set(),
            }

        aggregated = flows_by_receiver[receiver_address_sid]

        aggregated["flow_amount"] += transaction["flow_amount"]

        aggregated["tx_sids"].add(transaction["tx_sid"])

        if transaction_order < aggregated["earliest_order"]:
            aggregated["earliest_order"] = transaction_order
            aggregated["earliest_timestamp"] = transaction["timestamp"]

        if transaction_order > aggregated["latest_order"]:
            aggregated["latest_order"] = transaction_order
            aggregated["latest_timestamp"] = transaction["timestamp"]

    flows = []

    for receiver_address_sid, aggregated in flows_by_receiver.items():
        earliest_block_number, earliest_tx_index = aggregated["earliest_order"]
        latest_block_number, latest_tx_index = aggregated["latest_order"]

        flows.append(
            {
                "source_address_sid": starting_address,
                "target_address_sid": receiver_address_sid,
                "flow_amount": aggregated["flow_amount"],
                "earliest_block_number": earliest_block_number,
                "earliest_tx_index": earliest_tx_index,
                "earliest_timestamp": aggregated["earliest_timestamp"],
                "latest_block_number": latest_block_number,
                "latest_tx_index": latest_tx_index,
                "latest_timestamp": aggregated["latest_timestamp"],
                "transaction_count": len(aggregated["tx_sids"]),
            }
        )

    return flows


if __name__ == "__main__":
    # starting_address="0_bc1qs7pl5s5zc8je9c26jn2ymvs4ksqw3k4ngzeg92"
    # starting_address="0_12zsz1tbup22em1vnnoofoqgrfggxp4fby"
    starting_address="0_31x5dmjn25jqtmu4yrx579utmchblufwhy"

    transactions = get_bitcoin_outbound_transactions(
        starting_address=starting_address,
        start_date=date(2026, 1, 1),
        end_date=date(2026, 1, 3),
    )

    flows = aggregate_bitcoin_outbound_flows(
        starting_address=starting_address,
        transactions=transactions,
    )

    print(f"Transaction-receiver records: {len(transactions)}")
    for result in transactions:
        print(result)
    
    print()

    print(f"Aggregated outbound flows: {len(flows)}")
    for flow in flows:
        print(flow)

    total_flow = sum(flow["flow_amount"] for flow in flows)

    print("Total satoshi:", total_flow)
    print("Total BTC:", total_flow / Decimal("100000000"))
    
    create_sankey(flows)
