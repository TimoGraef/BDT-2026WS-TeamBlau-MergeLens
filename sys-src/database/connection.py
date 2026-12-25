"""Read the same local configuration as Docker Compose."""
import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv


def get_connection() -> psycopg.Connection:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    password = os.getenv("POSTGRES_PASSWORD")
    if not password:
        raise ValueError("Set POSTGRES_PASSWORD in sys-src/.env or the environment")
    return psycopg.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
        dbname=os.getenv("POSTGRES_DB", "mergelens"),
        user=os.getenv("POSTGRES_USER", "mergelens"),
        password=password, connect_timeout=10,
    )
