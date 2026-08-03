import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

DATA_DIR = Path(os.environ.get("DATA_DIR", Path.home() / ".bfv")).expanduser()

DB_PATH = DATA_DIR / "blockchain.duckdb"
TMP_DIR = DATA_DIR / "tmp"
PARQUET_DIR = DATA_DIR / "parquet"
LOG_DIR = DATA_DIR / "logs"
