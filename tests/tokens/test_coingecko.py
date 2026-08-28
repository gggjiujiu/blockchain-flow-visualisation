import requests

from backend import chains
from backend.tokens.coingecko import BASE_URL, Unreachable, fetch_token_info

ETHEREUM = chains.get("ethereum")
USDT = "0xdAC17F958D2ee523a2206206994597C13D831ec7"


class Response:
    """Stands in for requests.Response."""

    def __init__(self, status_code: int, body: dict) -> None:
        self.status_code = status_code
        self._body = body

    def json(self) -> dict:
        return self._body


class Requester:
    """Answers a fixed number of calls from a script, then raises if asked
    for more, so a test cannot silently make an extra request."""

    def __init__(self, *answers) -> None:
        self.answers = list(answers)
        self.urls: list[str] = []

    def __call__(self, url, timeout=None):
        self.urls.append(url)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def no_delay(monkeypatch):
    """Retries happen without this test waiting through the backoff."""
    monkeypatch.setattr("backend.tokens.coingecko.time.sleep", lambda seconds: None)


def test_a_found_token_is_returned_on_the_first_try(monkeypatch):
    body = {"data": {"attributes": {"symbol": "USDT", "decimals": 6}}}
    requester = Requester(Response(200, body))
    monkeypatch.setattr("backend.tokens.coingecko.requests.get", requester)

    assert fetch_token_info(ETHEREUM, USDT) == body
    assert len(requester.urls) == 1


def test_a_not_found_token_is_returned_not_raised(monkeypatch):
    body = {"errors": [{"status": "404", "title": "Not Found"}]}
    requester = Requester(Response(404, body))
    monkeypatch.setattr("backend.tokens.coingecko.requests.get", requester)

    assert fetch_token_info(ETHEREUM, USDT) == body


def test_the_url_is_lower_case_under_the_chains_network(monkeypatch):
    requester = Requester(Response(200, {}))
    monkeypatch.setattr("backend.tokens.coingecko.requests.get", requester)

    fetch_token_info(ETHEREUM, USDT)

    assert requester.urls == [f"{BASE_URL}/networks/eth/tokens/{USDT.lower()}"]


def test_a_rate_limit_is_retried_then_succeeds(monkeypatch):
    no_delay(monkeypatch)
    body = {"data": {"attributes": {"symbol": "USDT", "decimals": 6}}}
    requester = Requester(Response(429, {}), Response(200, body))
    monkeypatch.setattr("backend.tokens.coingecko.requests.get", requester)

    assert fetch_token_info(ETHEREUM, USDT) == body
    assert len(requester.urls) == 2


def test_a_connection_error_is_retried_then_succeeds(monkeypatch):
    no_delay(monkeypatch)
    body = {"data": {"attributes": {"symbol": "USDT", "decimals": 6}}}
    requester = Requester(requests.ConnectionError("no route"), Response(200, body))
    monkeypatch.setattr("backend.tokens.coingecko.requests.get", requester)

    assert fetch_token_info(ETHEREUM, USDT) == body


def test_failing_every_attempt_raises_unreachable(monkeypatch):
    no_delay(monkeypatch)
    requester = Requester(Response(429, {}), Response(429, {}), Response(429, {}))
    monkeypatch.setattr("backend.tokens.coingecko.requests.get", requester)

    try:
        fetch_token_info(ETHEREUM, USDT)
        assert False, "expected Unreachable"
    except Unreachable:
        pass

    assert len(requester.urls) == 3
