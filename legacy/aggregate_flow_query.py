from decimal import Decimal
from datetime import date, datetime, timezone
from pathlib import Path

import duckdb

from backend.config import DB_PATH
from legacy.aggregate_sankey import create_flow_analysis_page


def _date_to_ts(d: date, end_of_day: bool = False) -> int:
    t = datetime.max.time() if end_of_day else datetime.min.time()
    return int(datetime.combine(d, t, tzinfo=timezone.utc).timestamp())


def _aggregate_flow(aggregated: dict, flow_amount: Decimal, tx_sid: str, timestamp: int) -> None:
    aggregated["flow_amount"] += flow_amount
    aggregated["tx_sids"].add(tx_sid)
    if timestamp < aggregated["first_timestamp"]:
        aggregated["first_timestamp"] = timestamp
    if timestamp > aggregated["last_timestamp"]:
        aggregated["last_timestamp"] = timestamp


def _add_flow_percentages(flows: list[dict]) -> Decimal:
    total = sum((flow["flow_amount"] for flow in flows), Decimal(0))
    if total > 0:
        for flow in flows:
            flow["percentage_of_total_flow"] = flow["flow_amount"] / total * Decimal("100")
    return total


def _new_aggregated(timestamp: int) -> dict:
    return {
        "flow_amount": Decimal(0),
        "first_timestamp": timestamp,
        "last_timestamp": timestamp,
        "tx_sids": set(),
    }


def get_bitcoin_outbound_transactions(
    starting_address: str,
    start_date: date,
    end_date: date,
    db_path: Path = DB_PATH,
) -> list[dict]:
    con = duckdb.connect(str(db_path))
    starting_address = starting_address.lower()

    start_ts = _date_to_ts(start_date, False)
    end_ts = _date_to_ts(end_date, True)

    print(f"start_ts: {start_ts}, end_ts: {end_ts}")
    print()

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


def get_bitcoin_inbound_transactions(
    starting_address: str,
    start_date: date,
    end_date: date,
    db_path: Path = DB_PATH,
) -> list[dict]:
    con = duckdb.connect(str(db_path))
    starting_address = starting_address.lower()

    start_ts = _date_to_ts(start_date, False)
    end_ts = _date_to_ts(end_date, True)

    try:
        rows = con.execute(
            """
            WITH address_transactions AS (
                SELECT
                    tx_sid,
                    SUM(amount) AS address_output_amount
                FROM transfer_with_context
                WHERE receiver_address_sid = ?
                    AND category = 'deposit'
                    AND timestamp BETWEEN ? AND ?
                GROUP BY tx_sid
            ),
            transaction_inputs AS (
                SELECT
                    a.tx_sid,
                    a.address_output_amount,
                    SUM(w.amount) AS total_input_amount
                FROM address_transactions a
                JOIN transfer_with_context w
                    ON a.tx_sid = w.tx_sid
                WHERE w.category = 'withdrawal'
                GROUP BY
                    a.tx_sid,
                    a.address_output_amount
            )
            SELECT
                i.tx_sid,
                i.address_output_amount,
                i.total_input_amount,
                w.spender_address_sid,
                SUM(w.amount) AS source_input_amount,
                w.timestamp
            FROM transaction_inputs i
            JOIN transfer_with_context w
                ON i.tx_sid = w.tx_sid
            WHERE w.category = 'withdrawal'
            GROUP BY
                i.tx_sid,
                i.address_output_amount,
                i.total_input_amount,
                w.spender_address_sid,
                w.timestamp
            """,
            [starting_address, start_ts, end_ts],
        ).fetchall()
    finally:
        con.close()

    transactions = []

    for (
        tx_sid,
        address_output_amount,
        total_input_amount,
        spender_address_sid,
        source_input_amount,
        timestamp,
    ) in rows:
        flow_amount = (
            Decimal(source_input_amount)
            / Decimal(total_input_amount)
            * Decimal(address_output_amount)
        )

        transactions.append(
            {
                "tx_sid": tx_sid,
                "address_output_amount": address_output_amount,
                "total_input_amount": total_input_amount,
                "spender_address_sid": spender_address_sid,
                "source_input_amount": source_input_amount,
                "flow_amount": flow_amount,
                "timestamp": timestamp,
            }
        )

    return transactions


def get_bitcoin_inbound_mint_transactions(
    starting_address: str,
    start_date: date,
    end_date: date,
    db_path: Path = DB_PATH,
) -> list[dict]:
    con = duckdb.connect(str(db_path))
    starting_address = starting_address.lower()

    start_ts = _date_to_ts(start_date, False)
    end_ts = _date_to_ts(end_date, True)

    try:
        rows = con.execute(
            """
            SELECT
                tx_sid,
                SUM(amount) AS mint_amount,
                timestamp
            FROM transfer_with_context
            WHERE receiver_address_sid = ?
                AND category = 'mint'
                AND timestamp BETWEEN ? AND ?
            GROUP BY
                tx_sid,
                timestamp
            """,
            [starting_address, start_ts, end_ts],
        ).fetchall()
    finally:
        con.close()

    mint_transactions = []

    for tx_sid, mint_amount, timestamp in rows:
        mint_transactions.append(
            {
                "tx_sid": tx_sid,
                "mint_amount": Decimal(mint_amount),
                "timestamp": timestamp,
            }
        )

    return mint_transactions


def aggregate_bitcoin_outbound_flows(
    starting_address: str,
    transactions: list[dict],
) -> dict:
    starting_address = starting_address.lower()

    flows_by_receiver: dict[str, dict] = {}
    self_return: dict | None = None

    for transaction in transactions:
        receiver_address_sid = transaction["receiver_address_sid"]
        timestamp = transaction["timestamp"]

        # A → A: tracked separately
        if receiver_address_sid == starting_address:
            if self_return is None:
                self_return = _new_aggregated(timestamp)

            _aggregate_flow(
                self_return,
                transaction["flow_amount"],
                transaction["tx_sid"],
                timestamp,
            )
            continue

        # A → external address
        aggregated = flows_by_receiver.setdefault(
            receiver_address_sid,
            _new_aggregated(timestamp),
        )

        _aggregate_flow(
            aggregated,
            transaction["flow_amount"],
            transaction["tx_sid"],
            timestamp,
        )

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

    total_flow_amount = _add_flow_percentages(flows)

    return {
        "flows": flows,
        "summary": {
            "total_flow_amount": total_flow_amount,
            "counterparty_count": len(flows),
        },
        "self_return_summary": {
            "total_flow_amount": self_return["flow_amount"] if self_return else Decimal(0),
            "transaction_count": len(self_return["tx_sids"]) if self_return else 0,
            "first_timestamp": self_return["first_timestamp"] if self_return else None,
            "last_timestamp": self_return["last_timestamp"] if self_return else None,
        },
    }


def aggregate_bitcoin_inbound_flows(
    starting_address: str,
    transactions: list[dict],
    mint_transactions: list[dict],
) -> dict:
    starting_address = starting_address.lower()

    flows_by_sender: dict[str, dict] = {}

    # Aggregate normal external inbound flows
    for transaction in transactions:
        sender_address_sid = transaction["spender_address_sid"]
        timestamp = transaction["timestamp"]

        # A → A: excluded from external inbound flows
        if sender_address_sid == starting_address:
            continue

        # external address → A
        aggregated = flows_by_sender.setdefault(
            sender_address_sid,
            _new_aggregated(timestamp),
        )

        _aggregate_flow(
            aggregated,
            transaction["flow_amount"],
            transaction["tx_sid"],
            timestamp,
        )

    flows = []

    # Build external inbound flows
    for sender_address_sid, aggregated in flows_by_sender.items():
        flows.append(
            {
                "source_address_sid": sender_address_sid,
                "target_address_sid": starting_address,
                "flow_amount": aggregated["flow_amount"],
                "transaction_count": len(aggregated["tx_sids"]),
                "first_timestamp": aggregated["first_timestamp"],
                "last_timestamp": aggregated["last_timestamp"],
            }
        )

    # Aggregate mint inbound flows
    mint: dict | None = None

    for transaction in mint_transactions:
        if mint is None:
            mint = _new_aggregated(transaction["timestamp"])

        _aggregate_flow(
            mint,
            transaction["mint_amount"],
            transaction["tx_sid"],
            transaction["timestamp"],
        )

    # Add one special MINT → starting address flow
    if mint is not None:
        flows.append(
            {
                "source_address_sid": "MINT",
                "target_address_sid": starting_address,
                "flow_amount": mint["flow_amount"],
                "transaction_count": len(mint["tx_sids"]),
                "first_timestamp": mint["first_timestamp"],
                "last_timestamp": mint["last_timestamp"],
            }
        )

    # Includes external inbound and mint inbound
    total_flow_amount = _add_flow_percentages(flows)

    return {
        "flows": flows,
        "summary": {
            "total_flow_amount": total_flow_amount,
            "counterparty_count": len(flows_by_sender),
            "total_mint_amount": mint["flow_amount"] if mint else Decimal(0),
            "mint_transaction_count": len(mint["tx_sids"]) if mint else 0,
        },
    }


if __name__ == "__main__":
    # inbound and outbound
    # starting_address="0_31x5dmjn25jqtmu4yrx579utmchblufwhy"
    # inbound and mint
    # starting_address="0_bc1qkj8ehlpy9v57y3druzgr5xygsdqmy2lwcapd6hptyc2gryhll4jsmc7ja0"
    # only mint
    starting_address="0_35bpugmm4cod9dvwwdtjk1a4rdsce3ztvc"

    # ********** Inbound Flow **********
    print("********** Inbound Flow **********")
    transactions = get_bitcoin_inbound_transactions(
        starting_address=starting_address,
        start_date=date(2026, 1, 1),
        end_date=date(2026, 1, 3),
    )

    mint_transactions = get_bitcoin_inbound_mint_transactions(
        starting_address=starting_address,
        start_date=date(2026, 1, 1),
        end_date=date(2026, 1, 3),
    )

    inbound_result = aggregate_bitcoin_inbound_flows(
        starting_address=starting_address,
        transactions=transactions,
        mint_transactions=mint_transactions,
    )

    flows = inbound_result["flows"]
    inbound_summary = inbound_result["summary"]
    
    print(f"Mint transaction records: {len(mint_transactions)}")
    for result in mint_transactions:
        print(result)

    print()

    print(f"Transaction-sender records: {len(transactions)}")
    for result in transactions[:5]:
        print(result)
    
    print()

    print(f"Inbound flows: {len(flows)}")
    for flow in flows:
        print(flow)
    
    print()

    print("Inbound summary:")
    print(inbound_summary)
    print("Total inbound amount (BTC):", inbound_summary["total_flow_amount"] / Decimal("100000000"))
    print()

    print(
        "Percentage of Total Inflow:", 
        sum(
            flow["percentage_of_total_flow"]
            for flow in flows
        )
    )
    print()

    # ********** Outbound Flow **********
    print("********** Outbound Flow **********")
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
    outbound_summary = outbound_result["summary"]
    self_return_summary = outbound_result["self_return_summary"]

    print(f"Transaction-receiver records: {len(transactions)}")
    for result in transactions:
        print(result)
    
    print()

    print(f"Outbound flows: {len(flows)}")
    for flow in flows:
        print(flow)
    
    print()

    print("Outbound summary:")
    print(outbound_summary)
    print()

    print("Self-return summary:")
    print(self_return_summary)
    print()

    print("Total outbound amount (BTC):", outbound_summary["total_flow_amount"] / Decimal("100000000"))
    print()

    print(
        "Percentage of Total Outflow:", 
        sum(
            flow["percentage_of_total_flow"]
            for flow in flows
        )
    )

    create_flow_analysis_page(
        starting_address=starting_address,
        inbound_result=inbound_result,
        outbound_result=outbound_result,
    )