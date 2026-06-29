from datetime import datetime, timezone
from decimal import Decimal

import plotly.graph_objects as go


SATOSHIS_PER_BTC = Decimal("100000000")


def _format_timestamp(timestamp: int) -> str:
    return datetime.fromtimestamp(
        timestamp,
        tz=timezone.utc,
    ).strftime("%Y-%m-%d %H:%M:%S UTC")


def _to_btc(satoshis: Decimal) -> Decimal:
    return satoshis / SATOSHIS_PER_BTC


def create_sankey(
    flows: list[dict],
    outbound_summary: dict,
    self_return_summary: dict,
) -> None:
    if not flows:
        print("No external outbound flows available.")
        print("Sankey was not created.")
        return

    addresses = []
    address_to_index = {}

    target_amounts = {}

    sources = []
    targets = []
    values = []
    link_customdata = []

    starting_address = flows[0]["source_address_sid"]

    for flow in flows:
        source = flow["source_address_sid"]
        target = flow["target_address_sid"]

        if source not in address_to_index:
            address_to_index[source] = len(addresses)
            addresses.append(source)

        if target not in address_to_index:
            address_to_index[target] = len(addresses)
            addresses.append(target)

        amount_btc = _to_btc(flow["flow_amount"])

        target_amounts[target] = amount_btc

        transaction_count = flow["transaction_count"]

        first_interaction = _format_timestamp(
            flow["first_timestamp"]
        )

        last_interaction = _format_timestamp(
            flow["last_timestamp"]
        )

        percentage = flow["percentage_of_total_outflow"]

        sources.append(
            address_to_index[source]
        )

        targets.append(
            address_to_index[target]
        )

        values.append(
            float(amount_btc)
        )

        link_customdata.append(
            [
                source,
                target,
                f"{amount_btc:.8f} BTC",
                transaction_count,
                first_interaction,
                last_interaction,
                f"{percentage:.2f}%",
            ]
        )

    total_external_outbound_btc = _to_btc(outbound_summary["total_external_outbound"])    

    self_return_amount_btc = _to_btc(self_return_summary["self_return_amount"])

    node_customdata = []

    for address in addresses:
        if address == starting_address:
            node_customdata.append(
                (
                    f"Address: {address}<br>"
                    f"Total external outbound: "
                    f"{total_external_outbound_btc:.8f} BTC<br>"
                    f"Outbound destinations: "
                    f"{outbound_summary['outbound_destination_count']}<br>"
                    f"Self-return amount: "
                    f"{self_return_amount_btc:.8f} BTC<br>"
                    f"Self-return transactions: "
                    f"{self_return_summary['self_return_transaction_count']}"
                )
            )
        else:
            received_amount_btc = target_amounts[address]

            node_customdata.append(
                (
                    f"Address: {address}<br>"
                    f"Received attributed amount: "
                    f"{received_amount_btc:.8f} BTC"
                )
            )

    figure = go.Figure(
        go.Sankey(
            node={
                "label": addresses,
                "customdata": node_customdata,
                "hovertemplate": (
                    "%{customdata}"
                    "<extra></extra>"
                ),
            },
            link={
                "source": sources,
                "target": targets,
                "value": values,
                "customdata": link_customdata,
                "hovertemplate": (
                    "Source: %{customdata[0]}<br>"
                    "Target: %{customdata[1]}<br>"
                    "Attributed amount: %{customdata[2]}<br>"
                    "Transactions: %{customdata[3]}<br>"
                    "First interaction: %{customdata[4]}<br>"
                    "Last interaction: %{customdata[5]}<br>"
                    "Share of total outflow: %{customdata[6]}"
                    "<extra></extra>"
                ),
            },
        )
    )

    figure.update_layout(
        title_text="Bitcoin Outbound 1-Hop Flow",
        font_size=10,
    )

    figure.write_html(
        "bitcoin_sankey.html",
        auto_open=False,
    )

    print("Sankey saved to bitcoin_sankey.html")