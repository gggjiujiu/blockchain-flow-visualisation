import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

DB_PATH = Path(os.environ["DB_PATH"])
TMP_DIR = Path(os.environ["TMP_DIR"])