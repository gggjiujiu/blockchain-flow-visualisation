from backend import chains

BITCOIN = chains.get("bitcoin")
ETHEREUM = chains.get("ethereum")

# Checksummed as a block explorer shows it, which is how a contract address
# reaches the form.
USDT = "0xdAC17F958D2ee523a2206206994597C13D831ec7"


def test_token_sid_carries_the_ledger_not_the_address_prefix():
    assert ETHEREUM.token_sid("0xabc") == "ethereum-mainnet_0xabc"
    assert ETHEREUM.address_sid("0xabc") == "1_0xabc"


def test_token_sid_lowers_a_checksummed_address():
    assert ETHEREUM.token_sid(USDT) == f"ethereum-mainnet_{USDT.lower()}"


def test_naming_no_token_reports_the_chains_own_coin():
    assert chains.unit_for(BITCOIN, None) == chains.Unit(8, "BTC")


def test_a_token_the_registry_has_not_been_read_for_is_unknown():
    unit = chains.unit_for(ETHEREUM, ETHEREUM.token_sid(USDT))

    assert unit == chains.Unit(None, None)


def test_an_unknown_token_is_already_counted_in_its_smallest_unit():
    assert chains.Unit(None, None).scale == 1
    assert chains.Unit(8, "BTC").scale == 100_000_000
    assert chains.Unit(18, "ETH").scale == 10**18
