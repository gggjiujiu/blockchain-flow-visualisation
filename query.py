from datetime import date, datetime, timezone

import duckdb

from config import DB_PATH


def make_placeholders(items: list) -> str:
    return ", ".join("?" * len(items))


def to_timestamp_range(start_date: date, end_date: date) -> tuple[int, int]:
    start_ts = int(datetime(start_date.year, start_date.month, start_date.day, tzinfo=timezone.utc).timestamp())
    end_ts = int(datetime(end_date.year, end_date.month, end_date.day, 23, 59, 59, tzinfo=timezone.utc).timestamp())
    return start_ts, end_ts

def get_outbound_edges(
    conn: duckdb.DuckDBPyConnection,
    addresses: set[str],
    start_date: date,
    end_date: date,
) -> list[dict]:
    address_list = list(addresses)
    placeholders = make_placeholders(address_list)
    start_ts, end_ts = to_timestamp_range(start_date, end_date)

    rows = conn.execute(f"""
        SELECT spender_address_sid, tx_sid
        FROM transfer_with_context
        WHERE spender_address_sid IN ({placeholders})
        AND timestamp BETWEEN ? AND ?
    """, address_list + [start_ts, end_ts]).fetchall()

    if not rows:
        return []

    tx_to_spenders: dict[str, set[str]] = {}
    for spender, tx_sid in rows:
        if tx_sid not in tx_to_spenders:
            tx_to_spenders[tx_sid] = set()
        tx_to_spenders[tx_sid].add(spender)

    tx_list = list(tx_to_spenders.keys())
    placeholders2 = make_placeholders(tx_list)

    deposit_rows = conn.execute(f"""
        SELECT tx_sid, receiver_address_sid, amount
        FROM transfer_with_context
        WHERE category IN ('deposit', 'burn')
        AND tx_sid IN ({placeholders2})
    """, tx_list).fetchall()

    edge_map: dict[tuple, dict] = {}
    for tx_sid, receiver, amount in deposit_rows:
        target = receiver if receiver is not None else "BURN"
        for source in tx_to_spenders[tx_sid]:
            key = (source, target)
            if key not in edge_map:
                edge_map[key] = {"source": source, "target": target, "total_amount": 0, "tx_count": 0}
            edge_map[key]["total_amount"] += amount
            edge_map[key]["tx_count"] += 1

    return list(edge_map.values())


def get_inbound_edges(
    conn: duckdb.DuckDBPyConnection,
    addresses: set[str],
    start_date: date,
    end_date: date,
) -> list[dict]:
    address_list = list(addresses)
    placeholders = make_placeholders(address_list)
    start_ts, end_ts = to_timestamp_range(start_date, end_date)

    rows = conn.execute(f"""
        SELECT receiver_address_sid, tx_sid, amount
        FROM transfer_with_context
        WHERE receiver_address_sid IN ({placeholders})
        AND timestamp BETWEEN ? AND ?
    """, address_list + [start_ts, end_ts]).fetchall()

    if not rows:
        return []

    tx_to_receivers: dict[str, set[str]] = {}
    tx_to_amount: dict[tuple, int] = {}
    for receiver, tx_sid, amount in rows:
        if tx_sid not in tx_to_receivers:
            tx_to_receivers[tx_sid] = set()
        tx_to_receivers[tx_sid].add(receiver)
        tx_to_amount[(tx_sid, receiver)] = amount

    tx_list = list(tx_to_receivers.keys())
    placeholders2 = make_placeholders(tx_list)

    withdrawal_rows = conn.execute(f"""
        SELECT tx_sid, spender_address_sid
        FROM transfer_with_context
        WHERE category IN ('withdrawal', 'mint')
        AND tx_sid IN ({placeholders2})
    """, tx_list).fetchall()

    edge_map: dict[tuple, dict] = {}
    for tx_sid, spender in withdrawal_rows:
        source = spender if spender is not None else "MINT"
        for target in tx_to_receivers[tx_sid]:
            amount = tx_to_amount[(tx_sid, target)]
            key = (source, target)
            if key not in edge_map:
                edge_map[key] = {"source": source, "target": target, "total_amount": 0, "tx_count": 0}
            edge_map[key]["total_amount"] += amount
            edge_map[key]["tx_count"] += 1

    return list(edge_map.values())


if __name__ == "__main__":
    conn = duckdb.connect(str(DB_PATH))
    print("\n--- Outbound ---")
    edges = get_outbound_edges(
        conn,
        # addresses={"0_bc1qs7pl5s5zc8je9c26jn2ymvs4ksqw3k4ngzeg92"},
        addresses={"0_bc1pvad59hdlahwa66yv6qdn8vgd5d7p4usx88x54u0gqzz3y85yrcpq0fcfv2"},
        start_date=date(2026, 1, 1),
        end_date=date(2026, 1, 3),
    )

    print(f"Total edges: {len(edges)}")
    for edge in edges[:5]:
        print(edge)

    print("\n--- Inbound ---")
    inbound_edges = get_inbound_edges(
        conn,
        # addresses={"0_bc1qs7pl5s5zc8je9c26jn2ymvs4ksqw3k4ngzeg92"},
        addresses={"0_bc1pvad59hdlahwa66yv6qdn8vgd5d7p4usx88x54u0gqzz3y85yrcpq0fcfv2"},
        start_date=date(2026, 1, 1),
        end_date=date(2026, 1, 3),
    )
    print(f"Total edges: {len(inbound_edges)}")
    for edge in inbound_edges[:5]:
        print(edge)

    conn.close()
