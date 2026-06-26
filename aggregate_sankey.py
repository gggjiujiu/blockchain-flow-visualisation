from decimal import Decimal

import plotly.graph_objects as go


SATOSHIS_PER_BTC = Decimal("100000000")


def create_sankey(flows: list[dict]) -> None:
    addresses = []

    for flow in flows:
        source = flow["source_address_sid"]
        target = flow["target_address_sid"]

        if source not in addresses:
            addresses.append(source)

        if target not in addresses:
            addresses.append(target)

    address_to_index = {}

    for index, address in enumerate(addresses):
        address_to_index[address] = index

    sources = []
    targets = []
    values = []
    amount_labels = []

    for flow in flows:
        source = flow["source_address_sid"]
        target = flow["target_address_sid"]

        sources.append(address_to_index[source])
        targets.append(address_to_index[target])

        amount_btc = flow["flow_amount"] / SATOSHIS_PER_BTC
        print("source:", source)
        print("target:", target)
        print("flow_amount satoshi:", flow["flow_amount"])
        print("amount BTC:", amount_btc)
        print()
        values.append(float(amount_btc))
        amount_labels.append(f"{amount_btc:.8f} BTC")

    figure = go.Figure(
        go.Sankey(
            node={
                "label": addresses,
                "hovertemplate": (
                    "%{label}<br>"
                    "Amount: %{value:.8f} BTC"
                    "<extra></extra>"
                ),
            },
            link={
                "source": sources,
                "target": targets,
                "value": values,
                "customdata": amount_labels,
                "hovertemplate": (
                    "%{source.label} → %{target.label}<br>"
                    "Amount: %{customdata}"
                    "<extra></extra>"
                ),
            },
        )
    )

    figure.update_layout(
        title_text="Bitcoin Outbound 1-Hop Flow",
        font_size=10,
    )

    figure.write_html("bitcoin_sankey.html", auto_open=False)
    print("Sankey saved to bitcoin_sankey.html")