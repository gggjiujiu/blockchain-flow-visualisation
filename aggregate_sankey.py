from datetime import datetime, timezone
from decimal import Decimal

import plotly.graph_objects as go
from plotly.subplots import make_subplots


SATOSHIS_PER_BTC = Decimal("100000000")


def _format_timestamp(timestamp: int) -> str:
    return datetime.fromtimestamp(
        timestamp,
        tz=timezone.utc,
    ).strftime("%Y-%m-%d %H:%M:%S UTC")


def _format_optional_timestamp(timestamp: int | None) -> str:
    if timestamp is None:
        return "N/A"

    return _format_timestamp(timestamp)


def _to_btc(satoshis: Decimal) -> Decimal:
    return satoshis / SATOSHIS_PER_BTC


def _build_sankey_trace(
    flows: list[dict],
    starting_address: str,
    direction: str,
    summary: dict,
) -> go.Sankey:
    addresses = []
    address_to_index = {}

    sources = []
    targets = []
    values = []
    link_customdata = []

    address_flow_amounts = {}

    # retain the starting address node even if there are no external flows
    address_to_index[starting_address] = 0
    addresses.append(starting_address)

    if direction == "inbound":
        percentage_key = "percentage_of_total_inflow"
        total_amount_key = "total_external_inbound"
        count_key = "inbound_source_count"
        share_label = "Share of total inflow"
    else:
        percentage_key = "percentage_of_total_outflow"
        total_amount_key = "total_external_outbound"
        count_key = "outbound_destination_count"
        share_label = "Share of total outflow"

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

        if direction == "inbound":
            address_flow_amounts[source] = amount_btc
        else:
            address_flow_amounts[target] = amount_btc

        sources.append(address_to_index[source])
        targets.append(address_to_index[target])
        values.append(float(amount_btc))

        link_customdata.append(
            [
                source,
                target,
                f"{amount_btc:.8f} BTC",
                flow["transaction_count"],
                _format_timestamp(flow["first_timestamp"]),
                _format_timestamp(flow["last_timestamp"]),
                f"{flow[percentage_key]:.2f}%",
                share_label,
            ]
        )

    total_amount_btc = _to_btc(summary[total_amount_key])

    node_customdata = []

    for address in addresses:
        if address == starting_address:
            if direction == "inbound":
                node_customdata.append(
                    (
                        f"Address: {address}<br>"
                        f"Total external inbound: "
                        f"{total_amount_btc:.8f} BTC<br>"
                        f"Inbound sources: {summary[count_key]}"
                    )
                )
            else:
                node_customdata.append(
                    (
                        f"Address: {address}<br>"
                        f"Total external outbound: "
                        f"{total_amount_btc:.8f} BTC<br>"
                        f"Outbound destinations: {summary[count_key]}"
                    )
                )
        else:
            amount_btc = address_flow_amounts[address]

            if direction == "inbound":
                node_customdata.append(
                    (
                        f"Address: {address}<br>"
                        f"Attributed amount sent: "
                        f"{amount_btc:.8f} BTC"
                    )
                )
            else:
                node_customdata.append(
                    (
                        f"Address: {address}<br>"
                        f"Received attributed amount: "
                        f"{amount_btc:.8f} BTC"
                    )
                )

    return go.Sankey(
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
                "%{customdata[7]}: %{customdata[6]}"
                "<extra></extra>"
            ),
        },
    )


def create_flow_analysis_page(
    starting_address: str,
    inbound_result: dict,
    outbound_result: dict,
) -> None:
    starting_address = starting_address.lower()

    inbound_trace = _build_sankey_trace(
        flows=inbound_result["flows"],
        starting_address=starting_address,
        direction="inbound",
        summary=inbound_result["inbound_summary"],
    )

    outbound_trace = _build_sankey_trace(
        flows=outbound_result["flows"],
        starting_address=starting_address,
        direction="outbound",
        summary=outbound_result["outbound_summary"],
    )

    self_return_summary = outbound_result["self_return_summary"]

    self_return_amount_btc = _to_btc(
        self_return_summary["self_return_amount"]
    )

    self_return_first = _format_optional_timestamp(
        self_return_summary["self_return_first_timestamp"]
    )

    self_return_last = _format_optional_timestamp(
        self_return_summary["self_return_last_timestamp"]
    )

    figure = make_subplots(
        rows=2,
        cols=1,
        specs=[
            [{"type": "sankey"}],
            [{"type": "sankey"}],
        ],
        subplot_titles=[
            "Bitcoin Inbound 1-Hop Flow",
            "Bitcoin Outbound 1-Hop Flow",
        ],
        vertical_spacing=0.15,
    )

    figure.add_trace(
        inbound_trace,
        row=1,
        col=1,
    )

    figure.add_trace(
        outbound_trace,
        row=2,
        col=1,
    )

    # Main page title
    figure.add_annotation(
        x=0.5,
        y=1.0,
        xref="paper",
        yref="paper",
        xanchor="center",
        yanchor="middle",
        yshift=215,
        align="center",
        showarrow=False,
        text=(
            "<b>Bitcoin Address Flow Analysis</b><br>"
            f"Starting address: {starting_address}"
        ),
        font={
            "size": 20,
        },
    )

    # Self-return summary box
    figure.add_annotation(
        x=0.5,
        y=1.0,
        xref="paper",
        yref="paper",
        xanchor="center",
        yanchor="middle",
        yshift=105,
        align="left",
        showarrow=False,
        text=(
            "<b>Self-return activity</b><br>"
            f"Amount: {self_return_amount_btc:.8f} BTC<br>"
            f"Transactions: "
            f"{self_return_summary['self_return_transaction_count']}<br>"
            f"First occurrence: {self_return_first}<br>"
            f"Last occurrence: {self_return_last}"
        ),
        font={
            "size": 12,
        },
        bordercolor="#B8C0CC",
        borderwidth=1,
        borderpad=10,
        bgcolor="rgba(245, 247, 250, 0.95)",
    )

    figure.update_layout(
        font_size=10,
        height=1250,
        margin={
            "t": 330,
            "b": 50,
            "l": 50,
            "r": 50,
        },
    )

    figure.write_html(
        "bitcoin_flow_analysis.html",
        auto_open=False,
    )

    print(
        "Flow analysis saved to "
        "bitcoin_flow_analysis.html"
    )