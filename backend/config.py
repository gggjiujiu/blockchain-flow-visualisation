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

CSV_STAGING_DIR = RAW_DIR / "csv_staging"
PARQUET_DIR = RAW_DIR / "parquet"
