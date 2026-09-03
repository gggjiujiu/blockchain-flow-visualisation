"""HTTP access to the query engine.

Run it with:
    uvicorn backend.api:app --reload --reload-dir backend --port 8000
"""

# import logging
import time
from dataclasses import asdict
from datetime import date
from fractions import Fraction

from fastapi import FastAPI, HTTPException

from backend import chains, db
from backend.chains import Unit
from backend.engine import methods
from backend.engine.datasource import has_entries
from backend.engine.edges import Limits
from backend.engine.query import build_edges
from backend.labels.services import Labels
from backend.logsetup import setup_logging
from backend.sankey.assemble import assemble, to_dict
from backend.timeutil import window_bounds
from backend.tokens.services import unit_for

# Problems in the request or in the data the request asks about: a wrong
# chain, an address with no passbook, a negative balance. Anything else is
# a bug here and is left to become a 500.
CLIENT_ERRORS = (ValueError, RuntimeError, KeyError)

# Two ways to watch what a label or token lookup found. Uncomment the
# import above with this one for a persisted log file plus the console,
# the same as every CLI entry point gets:
# setup_logging("api")
# Or console only, no file, easy to switch off again by commenting out:
# logging.getLogger("backend").setLevel(logging.INFO)
# logging.getLogger("backend").addHandler(logging.StreamHandler())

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
    the unit its amounts are in, and how long the query took.

    address and token both come in plain, without the chain prefix the data
    uses; token is a contract address.

    method has no default: which deposits a spend draws on changes the answer.

    min_amount is in the same unit as the answer, so whole coins when the
    token is known and smallest units when it is not. Amounts going back out
    are always in smallest units."""
    started = time.monotonic()
    try:
        chain_info = chains.get(chain)
        drain = methods.get(method)
        window_start_ts, before_ts = window_bounds(window_start, window_end)

        # The form asks for a plain address and a plain contract address;
        # the data names both with a chain in front and in lower case.
        seed = chain_info.address_sid(address)
        token_sid = chain_info.token_sid(token) if token else None
        if chain_info.token_required and token_sid is None:
            raise ValueError(f"{chain_info.id} queries must name a token")

        # One per request: it holds a snapshot of the label cache, and a
        # long-lived one would never see what other runs have looked up.
        labels = Labels(chain_info)

        with db.connect(read_only=True) as conn:
            if has_entries(conn, chain_info, seed, token_sid):
                unit = unit_for(chain_info, token_sid)
                # Fraction keeps the decimal exact; float would not.
                limits = Limits(max_in_hops, max_out_hops,
                                Fraction(min_amount) * unit.scale,
                                max_passbook_rows)
                edges = build_edges(conn, chain_info, seed, window_start_ts,
                                    drain, labels, before_ts, token_sid, limits)
            else:
                # Nothing to trace and nothing worth asking a label or token
                # service about, so the picture is the empty one either
                # would have produced anyway.
                unit = Unit(None, None)
                edges = []
    except CLIENT_ERRORS as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    graph = assemble(edges, labels)
    return {
        **to_dict(graph),
        "unit": asdict(unit),
        "elapsed_ms": round((time.monotonic() - started) * 1000),
    }
