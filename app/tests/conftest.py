import sys
import uuid
from pathlib import Path

import psycopg2
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))


@pytest.fixture
def db(monkeypatch):
    """A temporary PostgreSQL schema, so tests never touch saved results."""
    name = f"test_{uuid.uuid4().hex}"
    conn = psycopg2.connect("")
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute(f"CREATE SCHEMA {name}")
    cur.execute(f"SET search_path = {name}")
    monkeypatch.setenv("PGOPTIONS", f"-c search_path={name}")  # used by pipeline.run
    yield cur
    cur.execute(f"DROP SCHEMA {name} CASCADE")
    conn.close()


@pytest.fixture
def conn(db):
    """A second connection to the same temporary schema, as the code opens it."""
    connection = psycopg2.connect("")
    yield connection
    connection.close()
