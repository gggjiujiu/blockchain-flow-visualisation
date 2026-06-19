from datetime import date, datetime, timezone

import duckdb

from config import DB_PATH


def get_outbound_edges(
    conn: duckdb.DuckDBPyConnection,
    addresses: set[str],
    start_date: date,
    end_date: date,
) -> list[dict]:
    address_list = list(addresses)
    placeholders = ", ".join("?" * len(address_list))

    start_ts = int(datetime(start_date.year, start_date.month, start_date.day, tzinfo=timezone.utc).timestamp())
    end_ts = int(datetime(end_date.year, end_date.month, end_date.day, 23, 59, 59, tzinfo=timezone.utc).timestamp())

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
    placeholders2 = ", ".join("?" * len(tx_list))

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
                edge_map[key] = {"source": source, "target": receiver, "total_amount": 0, "tx_count": 0}
            edge_map[key]["total_amount"] += amount
            edge_map[key]["tx_count"] += 1

    return list(edge_map.values())


if __name__ == "__main__":
    conn = duckdb.connect(str(DB_PATH))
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

    conn.close()
