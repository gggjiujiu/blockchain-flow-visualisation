import json

import pytest

from backend import chains
from backend.chains import Unit
from backend.tokens import cache, coingecko, services
from backend.tokens.services import from_response, unit_for

ETHEREUM = chains.get("ethereum")
BITCOIN = chains.get("bitcoin")
USDT_ADDRESS = "0xdac17f958d2ee523a2206206994597c13d831ec7"

FOUND = {"data": {"attributes": {"symbol": "USDT", "decimals": 6}}}
NOT_FOUND = {"errors": [{"status": "404", "title": "Not Found"}]}


# from_response


def test_a_found_token_reads_back_its_unit():
    assert from_response(FOUND) == Unit(6, "USDT")


def test_a_not_found_token_has_no_unit():
    assert from_response(NOT_FOUND) is None


def test_a_response_missing_decimals_is_unknown():
    assert from_response({"data": {"attributes": {"symbol": "USDT"}}}) is None


def test_an_empty_response_is_unknown():
    assert from_response({}) is None


# unit_for, native coin


def test_no_token_reports_the_chains_own_coin():
    assert unit_for(ETHEREUM, None) == Unit(18, "ETH")
    assert unit_for(BITCOIN, None) == Unit(8, "BTC")


def test_a_chain_with_no_token_source_is_unknown(caplog):
    # No chain reaching here should have a token_sid at all; guarded so a
    # mistake elsewhere builds no nonsense URL.
    unit = unit_for(BITCOIN, "bitcoin-mainnet_0xabc")

    assert unit == Unit(None, None)
    assert "no token metadata source" in caplog.text


# unit_for, reading the cache


@pytest.fixture
def token_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "TOKENS_DIR", tmp_path)
    return tmp_path


def test_a_cached_token_reads_back_without_asking(token_dir, monkeypatch, caplog):
    caplog.set_level("INFO")
    cache.append(cache.tokens_path(ETHEREUM),
                cache.token_record(USDT_ADDRESS, FOUND))

    def refuse(chain, address):
        raise AssertionError("should not have asked the service")
    monkeypatch.setattr(coingecko, "fetch_token_info", refuse)

    unit = unit_for(ETHEREUM, ETHEREUM.token_sid(USDT_ADDRESS))

    assert unit == Unit(6, "USDT")
    assert "from cache" in caplog.text


def test_an_uncached_token_is_unknown_when_fetching_is_off(token_dir, monkeypatch):
    monkeypatch.setattr(services, "COINGECKO_FETCH", False)

    def refuse(chain, address):
        raise AssertionError("should not have asked the service")
    monkeypatch.setattr(coingecko, "fetch_token_info", refuse)

    unit = unit_for(ETHEREUM, ETHEREUM.token_sid(USDT_ADDRESS))

    assert unit == Unit(None, None)


# unit_for, asking the service


@pytest.fixture
def fetching(monkeypatch):
    monkeypatch.setattr(services, "COINGECKO_FETCH", True)


def test_a_found_token_is_asked_about_and_kept(token_dir, fetching, monkeypatch):
    monkeypatch.setattr(coingecko, "fetch_token_info",
                        lambda chain, address: FOUND)

    unit = unit_for(ETHEREUM, ETHEREUM.token_sid(USDT_ADDRESS))

    assert unit == Unit(6, "USDT")
    stored = json.loads(cache.tokens_path(ETHEREUM).read_text())
    assert stored["address"] == USDT_ADDRESS
    assert stored["response"] == FOUND


def test_the_same_token_is_only_ever_asked_about_once(token_dir, fetching, monkeypatch):
    asked = []
    def answer(chain, address):
        asked.append(address)
        return FOUND
    monkeypatch.setattr(coingecko, "fetch_token_info", answer)

    unit_for(ETHEREUM, ETHEREUM.token_sid(USDT_ADDRESS))
    unit_for(ETHEREUM, ETHEREUM.token_sid(USDT_ADDRESS))

    assert len(asked) == 1


def test_a_not_found_token_is_kept_as_a_negative_answer(token_dir, fetching, monkeypatch):
    asked = []
    def answer(chain, address):
        asked.append(address)
        return NOT_FOUND
    monkeypatch.setattr(coingecko, "fetch_token_info", answer)

    first = unit_for(ETHEREUM, ETHEREUM.token_sid(USDT_ADDRESS))
    second = unit_for(ETHEREUM, ETHEREUM.token_sid(USDT_ADDRESS))

    assert first == Unit(None, None)
    assert second == Unit(None, None)
    assert len(asked) == 1


def test_an_unreachable_service_is_not_cached(token_dir, fetching, monkeypatch):
    def refuse(chain, address):
        raise coingecko.Unreachable("rate limited")
    monkeypatch.setattr(coingecko, "fetch_token_info", refuse)

    unit = unit_for(ETHEREUM, ETHEREUM.token_sid(USDT_ADDRESS))

    assert unit == Unit(None, None)
    assert not cache.tokens_path(ETHEREUM).exists()
