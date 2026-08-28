import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

DATA_DIR = Path(os.environ.get("DATA_DIR", Path.home() / ".bfv")).expanduser()
# Raw ingestion artifacts (parquet, pre-conversion csv staging) can live on a
# separate volume from the database; defaults to DATA_DIR when not set.
RAW_DIR = Path(os.environ.get("RAW_DIR", DATA_DIR)).expanduser()

DB_PATH = DATA_DIR / "blockchain.duckdb"
SPILL_DIR = DATA_DIR / "duckdb_spill"
LOG_DIR = DATA_DIR / "logs"
LABELS_DIR = DATA_DIR / "labels"
TOKENS_DIR = DATA_DIR / "tokens"

CSV_STAGING_DIR = RAW_DIR / "csv_staging"
PARQUET_DIR = RAW_DIR / "parquet"

# Address labels. Without a key the GraphSense client cannot run at all,
# which is the hardest of the two off switches.
GRAPHSENSE_API_KEY = os.environ.get("GRAPHSENSE_API_KEY")
# Ceiling on how many requests one process may send, so a loop that goes
# wrong stops instead of hammering someone else's service.
GRAPHSENSE_MAX_REQUESTS = int(os.environ.get("GRAPHSENSE_MAX_REQUESTS", "500"))

# Token metadata. CoinGecko's keyless endpoint needs no key, so there is
# nothing to gate on the way GRAPHSENSE_API_KEY gates the label lookup;
# this is the explicit switch that takes its place. Off by default, so a
# fresh checkout never calls out over the network on its own.
COINGECKO_FETCH = os.environ.get("COINGECKO_FETCH", "").lower() == "true"
