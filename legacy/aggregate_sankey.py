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

    # add the starting address to the node list before processing flows
    address_to_index[starting_address] = 0
    addresses.append(starting_address)

    if direction == "inbound":
        share_label = "Share of total inflow"
    else:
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

        if direction == "inbound" and source == "MINT":
            amount_label = "Minted amount"
            transaction_label = "Mint transactions"
            first_time_label = "First mint"
            last_time_label = "Last mint"
        else:
            amount_label = "Attributed amount"
            transaction_label = "Transactions"
            first_time_label = "First interaction"
            last_time_label = "Last interaction"

        link_customdata.append(
            [
                source,
                target,
                f"{amount_btc:.8f} BTC",
                flow["transaction_count"],
                _format_timestamp(flow["first_timestamp"]),
                _format_timestamp(flow["last_timestamp"]),
                f"{flow['percentage_of_total_flow']:.2f}%",
                share_label,
                amount_label,
                transaction_label,
                first_time_label,
                last_time_label,
            ]
        )

    total_amount_btc = _to_btc(summary["total_flow_amount"])

    if direction == "inbound":
        total_mint_amount_btc = _to_btc(
            summary["total_mint_amount"]
        )

    node_customdata = []

    for address in addresses:
        if address == starting_address:
            if direction == "inbound":
                node_customdata.append(
                    (
                        f"Address: {address}<br>"
                        f"Total inbound: "
                        f"{total_amount_btc:.8f} BTC<br>"
                        f"Minted inbound amount: "
                        f"{total_mint_amount_btc:.8f} BTC<br>"
                        f"External sources: "
                        f"{summary['counterparty_count']}<br>"
                        f"Mint transactions: "
                        f"{summary['mint_transaction_count']}"
                    )
                )
            else:
                node_customdata.append(
                    (
                        f"Address: {address}<br>"
                        f"Total outbound: "
                        f"{total_amount_btc:.8f} BTC<br>"
                        f"External destinations: {summary['counterparty_count']}"
                    )
                )
        else:
            amount_btc = address_flow_amounts[address]

            if direction == "inbound":
                if address == "MINT":
                    node_customdata.append(
                        (
                            "Source type: Bitcoin coinbase mint<br>"
                            f"Minted amount: "
                            f"{amount_btc:.8f} BTC"
                        )
                    )
                else:
                    node_customdata.append(
                        (
                            f"Address: {address}<br>"
                            f"Attributed inbound amount: "
                            f"{amount_btc:.8f} BTC"
                        )
                    )
            else:
                node_customdata.append(
                    (
                        f"Address: {address}<br>"
                        f"Attributed outbound amount: "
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
                "%{customdata[8]}: %{customdata[2]}<br>"
                "%{customdata[9]}: %{customdata[3]}<br>"
                "%{customdata[10]}: %{customdata[4]}<br>"
                "%{customdata[11]}: %{customdata[5]}<br>"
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
        summary=inbound_result["summary"],
    )

    outbound_trace = _build_sankey_trace(
        flows=outbound_result["flows"],
        starting_address=starting_address,
        direction="outbound",
        summary=outbound_result["summary"],
    )

    self_return_summary = outbound_result["self_return_summary"]

    self_return_amount_btc = _to_btc(
        self_return_summary["total_flow_amount"]
    )

    self_return_first = _format_optional_timestamp(
        self_return_summary["first_timestamp"]
    )

    self_return_last = _format_optional_timestamp(
        self_return_summary["last_timestamp"]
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
            f"{self_return_summary['transaction_count']}<br>"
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