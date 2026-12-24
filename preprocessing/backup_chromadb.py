# backup_chromadb.py

import shutil
import datetime

# Ensure repo root is on sys.path so `core` imports work when running from preprocessing/ ------
import sys
from pathlib import Path

repo_root = Path(__file__).resolve().parents[1]
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))
# ----------------------------------------------------------------------------------------------

from core.path_settings import CHROMA_DIR

def backup_database():
    source = CHROMA_DIR
    timestamp = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
    destination = Path(f"backup_chroma_db_{timestamp}")
    shutil.copytree(source, destination)
    print(f"Database backed up to {destination} (from {source})")

if __name__ == "__main__":
    backup_database()
