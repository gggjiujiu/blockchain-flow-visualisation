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

    start_ts = int(datetime.combine(start_date, datetime.min.time(), tzinfo=timezone.utc).timestamp())
    end_ts = int(datetime.combine(end_date, datetime.max.time(), tzinfo=timezone.utc).timestamp())
    # print(f"start_ts: {start_ts}, end_ts: {end_ts}")
    # print()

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
                o.timestamp
            FROM transaction_inputs i
            JOIN transfer_with_context o
                ON i.tx_sid = o.tx_sid
            WHERE o.category = 'deposit'
            GROUP BY
                i.tx_sid,
                i.address_input_amount,
                i.total_input_amount,
                o.receiver_address_sid,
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
                "timestamp": timestamp,
            }
        )

    return transactions


def aggregate_bitcoin_outbound_flows(
    starting_address: str,
    transactions: list[dict],
) -> dict:
    starting_address = starting_address.lower()

    flows_by_receiver: dict[str, dict] = {}

    self_return_amount = Decimal(0)
    self_return_tx_sids = set()
    self_return_first_timestamp = None
    self_return_last_timestamp = None

    for transaction in transactions:
        receiver_address_sid = transaction["receiver_address_sid"]
        timestamp = transaction["timestamp"]

        # A → A: tracked separately, excluded from external outbound flows
        if receiver_address_sid == starting_address:
            self_return_amount += transaction["flow_amount"]
            self_return_tx_sids.add(transaction["tx_sid"])

            self_return_first_timestamp = (
                min(timestamp, self_return_first_timestamp) 
                if self_return_first_timestamp 
                else timestamp
            )

            self_return_last_timestamp = (
                max(timestamp, self_return_last_timestamp) 
                if self_return_last_timestamp 
                else timestamp
            )

            continue

        # A → external address
        aggregated = flows_by_receiver.setdefault(receiver_address_sid, {
            "flow_amount": Decimal(0),
            "first_timestamp": timestamp,
            "last_timestamp": timestamp,
            "tx_sids": set(),
        })

        aggregated["flow_amount"] += transaction["flow_amount"]
        aggregated["tx_sids"].add(transaction["tx_sid"])

        if timestamp < aggregated["first_timestamp"]:
            aggregated["first_timestamp"] = timestamp

        if timestamp > aggregated["last_timestamp"]:
            aggregated["last_timestamp"] = timestamp

    flows = []

    for receiver_address_sid, aggregated in flows_by_receiver.items():
        flows.append(
            {
                "source_address_sid": starting_address,
                "target_address_sid": receiver_address_sid,
                "flow_amount": aggregated["flow_amount"],
                "transaction_count": len(aggregated["tx_sids"]),
                "first_timestamp": aggregated["first_timestamp"],
                "last_timestamp": aggregated["last_timestamp"],
            }
        )
    
    total_external_outbound = sum(
        (flow["flow_amount"] for flow in flows),
        Decimal(0),
    )

    if total_external_outbound > 0:
        for flow in flows:
            flow["percentage_of_total_outflow"] = (
                flow["flow_amount"]
                / total_external_outbound
                * Decimal("100")
            )

    return {
        "flows": flows,
        "outbound_summary": {
            "total_external_outbound": total_external_outbound,
            "outbound_destination_count": len(flows),
        },
        "self_return_summary": {
            "self_return_amount": self_return_amount,
            "self_return_transaction_count": len(self_return_tx_sids),
            "self_return_first_timestamp": self_return_first_timestamp,
            "self_return_last_timestamp": self_return_last_timestamp,
        },
    }


if __name__ == "__main__":
    # starting_address="0_bc1qs7pl5s5zc8je9c26jn2ymvs4ksqw3k4ngzeg92"
    # starting_address="0_12zsz1tbup22em1vnnoofoqgrfggxp4fby"
    starting_address="0_31x5dmjn25jqtmu4yrx579utmchblufwhy"

    transactions = get_bitcoin_outbound_transactions(
        starting_address=starting_address,
        start_date=date(2026, 1, 1),
        end_date=date(2026, 1, 3),
    )

    outbound_result = aggregate_bitcoin_outbound_flows(
        starting_address=starting_address,
        transactions=transactions,
    )
    
    flows = outbound_result["flows"]
    outbound_summary = outbound_result["outbound_summary"]
    self_return_summary = outbound_result["self_return_summary"]

    print(f"Transaction-receiver records: {len(transactions)}")
    for result in transactions:
        print(result)
    
    print()

    print(f"External outbound flows: {len(flows)}")
    for flow in flows:
        print(flow)
    
    print()

    print("Outbound summary:")
    print(outbound_summary)
    print()

    print("Self-return summary:")
    print(self_return_summary)
    print()

    total_flow = sum(flow["flow_amount"] for flow in flows)

    print("Total satoshi:", total_flow)
    print("Total BTC:", total_flow / Decimal("100000000"))

    create_sankey(
        flows=outbound_result["flows"],
        outbound_summary=outbound_result["outbound_summary"],
        self_return_summary=outbound_result["self_return_summary"],
    )