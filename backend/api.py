"""HTTP access to the query engine.

Run it with:
    uvicorn backend.api:app --reload --reload-dir backend --port 8000
"""

import time
from datetime import date
from fractions import Fraction

from fastapi import FastAPI, HTTPException

from backend import chains, db
from backend.engine import methods
from backend.engine.edges import Limits
from backend.engine.query import build_edges
from backend.sankey.assemble import assemble, to_dict
from backend.timeutil import window_bounds

# Problems in the request or in the data the request asks about: a wrong
# chain, an address with no passbook, a negative balance. Anything else is
# a bug here and is left to become a 500.
CLIENT_ERRORS = (ValueError, RuntimeError, KeyError)

app = FastAPI(title="Blockchain flow visualisation")


@app.get("/api/query")
def query(
    address: str,
    window_start: date,
    method: str,
    chain: str = "bitcoin",
    window_end: date | None = None,
    max_in_hops: int = Limits.max_in_hops,
    max_out_hops: int = Limits.max_out_hops,
    min_amount: str = "0",
    max_passbook_rows: int = Limits.max_passbook_rows,
    token: str | None = None,
) -> dict:
    """Trace one seed address's in-window money and return the Sankey graph,
    with how long the query took.

    address comes in plain, without the chain prefix the data uses.

    method has no default. Which deposits a spend draws on changes the
    answer, so a query has to say which one it means.

    min_amount comes in as whole coins and is converted here; every amount
    going back out is in the smallest unit."""
    started = time.monotonic()
    try:
        chain_info = chains.get(chain)
        drain = methods.get(method)
        # Fraction keeps the decimal exact; float would not.
        limits = Limits(max_in_hops, max_out_hops,
                        Fraction(min_amount) * chain_info.unit_scale,
                        max_passbook_rows)
        window_start_ts, before_ts = window_bounds(window_start, window_end)

        # The form asks for a plain address; the data names it with a chain
        # prefix and in lower case.
        seed = chain_info.address_sid(address)

        with db.connect(read_only=True) as conn:
            edges = build_edges(conn, chain_info, seed, window_start_ts,
                                drain, before_ts, token, limits)
    except CLIENT_ERRORS as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    graph = assemble(edges)
    return {
        **to_dict(graph),
        "elapsed_ms": round((time.monotonic() - started) * 1000),
    }
