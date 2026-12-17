# Databases package (MongoDB Atlas + local JSON/CSV fallback)
import sys
from pathlib import Path

_DB_DIR = str(Path(__file__).resolve().parent)
if _DB_DIR not in sys.path:
    sys.path.insert(0, _DB_DIR)
