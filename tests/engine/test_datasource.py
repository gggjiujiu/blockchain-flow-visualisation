import duckdb
import pytest

from backend import chains
from backend.engine.datasource import has_entries
from backend.init_db import CREATE_LEDGER_SQL

BITCOIN = chains.get("bitcoin")
ETHEREUM = chains.get("ethereum")


@pytest.fixture
def conn():
    """An in-memory database with the real ledger schema, one chain, one
    row on record."""
    c = duckdb.connect()
    c.execute("CREATE SCHEMA bitcoin")
    c.execute(CREATE_LEDGER_SQL.format(table=BITCOIN.ledger_table))
    c.execute(f"""
        INSERT INTO {BITCOIN.ledger_table} VALUES
        ('0_1alice', 'bitcoin-mainnet_native', 1, 0, 0, 'tx1', '5', 100,
         DATE '2011-06-13')
    """)
    return c


def test_a_recorded_address_has_entries(conn):
    assert has_entries(conn, BITCOIN, "0_1alice")


def test_an_address_never_seen_has_none(conn):
    assert not has_entries(conn, BITCOIN, "0_1stranger")


def test_the_right_token_matches(conn):
    assert has_entries(conn, BITCOIN, "0_1alice", "bitcoin-mainnet_native")


def test_the_wrong_token_does_not_match(conn):
    assert not has_entries(conn, BITCOIN, "0_1alice", "bitcoin-mainnet_0xnope")
