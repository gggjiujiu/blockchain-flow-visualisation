# Blockchain flow visualisation

## Setup

- Python 3.10 or newer.
- Node.js 24.x recommended.

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt
cd frontend && npm install && cd ..
cp .env.example .env        # every setting is optional and explained there
```

## External services

| Service | What for | Access |
|---|---|---|
| [FairOnChain](https://www.faironchain.org/datasets) | The raw daily dumps `ingestion.ingest` downloads | Free, no registration |
| [GeckoTerminal](https://www.geckoterminal.com/dex-api) | Token symbol and decimals | Free, no key, and off unless `COINGECKO_FETCH=true` |
| [WalletExplorer](https://www.walletexplorer.com/api) | The original capitalisation of a Bitcoin address | Free, no key |
| [Iknaio GraphSense tag API](https://github.com/graphsense/graphsense-lib/blob/master/clients/python/docs/BulkApi.md#bulk_json) | Address labels, which decide where a trace stops | Needs `GRAPHSENSE_API_KEY` |

Without the key, and with the flag off, only the local caches are used and
nothing is looked up over the network.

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

To preview the graph without a backend or database, run:

```bash
cd frontend && MOCK=1 npm run dev
```

Open http://localhost:5173. In **Seed address**, enter a filename from
`frontend/mock/` without `.json`, such as `blend`. Select any **Method**,
fill in **Window start**, and click **Trace**.

Mock mode displays the test data stored in the selected JSON file.
Changing the method or other settings does not change the graph,
although the summary on the right still shows your selected settings.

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
