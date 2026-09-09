# Blockchain flow visualisation

## Setup

Python 3.10 or newer, Node 20.19 or newer.

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt
cd frontend && npm install && cd ..
cp .env.example .env        # every setting is optional and explained there
```

## Loading data

Dates are inclusive, and the ledger build needs them explicitly.

```bash
.venv/bin/python -m backend.init_db
.venv/bin/python -m backend.ingestion.ingest bitcoin 2011-06-01 2011-06-30
.venv/bin/python -m backend.ledger.build bitcoin 2011-06-01 2011-06-30
```

## Running

The API and the front end run side by side, and the page is then on
http://localhost:5173.

```bash
.venv/bin/uvicorn backend.api:app --port 8000
cd frontend && npm run dev
```

To work on the picture without a database, run the front end against the
saved fixtures and type a fixture's name into the address field:

```bash
cd frontend && MOCK=1 npm run dev
```

## Tests

```bash
.venv/bin/python -m pytest tests -q
```

## Layout

| Path | What is in it |
|---|---|
| `backend/ingestion/`, `backend/ledger/` | Raw dumps into the ledger table |
| `backend/engine/` | Replays one address's passbook by the chosen method (FIFO, LIFO or haircut), then traces outwards hop by hop |
| `backend/labels/`, `backend/tokens/` | Address labels, token symbol and decimals |
| `backend/sankey/`, `backend/api.py` | Edges into the graph the front end asks for |
| `frontend/src/` | The query form and the diagram |
| `benchmark/`, `case_study/` | Measurements and the case study |

`backend/labels/stop_concepts/vendor/concepts.yaml` is GraphSense's taxonomy,
used unmodified under the MIT licence.
