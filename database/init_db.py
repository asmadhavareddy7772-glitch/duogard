"""Database initialization script for local SQLite or cloud PostgreSQL."""

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.app import create_app


if __name__ == "__main__":
    app = create_app()
    print(f"DuoGuard database initialized successfully: {app.config['DATABASE_URL']}")

