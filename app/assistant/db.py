"""Short transactions. Model calls run outside these transaction boundaries."""
import hashlib
import json
import os
from functools import lru_cache

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

load_dotenv()


@lru_cache
def database():
    url = make_url(os.environ["DATABASE_URL"])
    if url.get_backend_name() != "postgresql":
        raise ValueError("PostgreSQL is required")
    return create_engine(url.set(drivername="postgresql+psycopg"), pool_pre_ping=True,
                         pool_size=5, max_overflow=5, pool_timeout=5,
                         connect_args={"connect_timeout": 5, "options": "-c statement_timeout=5000 -c lock_timeout=3000"})


def execute(conn, sql, **params):
    return conn.execute(text(sql), params)


def digest(value: str) -> str:
    """Return the SHA-256 hash of text as a 64-character hexadecimal string."""
    data = value.encode("utf-8")
    hashed_data = hashlib.sha256(data)
    return hashed_data.hexdigest()


def encode(value):
    return json.dumps(value, sort_keys=True, default=str, ensure_ascii=False)
