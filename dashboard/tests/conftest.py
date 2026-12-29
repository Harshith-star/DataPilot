import os
import socket
import sys
import uuid
from pathlib import Path

import psycopg2
import pytest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Pages may talk to PostgreSQL (which does not use Python sockets) and nothing else."""
    def refuse(*args, **kwargs):
        raise AssertionError("A page tried to open a network connection")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.delenv("DEMO", raising=False)  # its banner would look like an empty-state message


def make_schema(monkeypatch, *files):
    name = f"test_{uuid.uuid4().hex}"
    conn = psycopg2.connect("", options=f"-c search_path={name}")
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(f"CREATE SCHEMA {name}")
        for file in files:
            cur.execute(Path("/demo", file).read_text())
    monkeypatch.setenv("PGOPTIONS", f"-c search_path={name}")
    yield conn
    with conn.cursor() as cur:
        cur.execute(f"DROP SCHEMA {name} CASCADE")
    conn.close()


@pytest.fixture
def saved(monkeypatch):
    """The demo export in a temporary schema, so tests never touch other data."""
    yield from make_schema(monkeypatch, "schema.sql", "demo.sql")


@pytest.fixture
def empty(monkeypatch):
    yield from make_schema(monkeypatch, "schema.sql")


@pytest.fixture
def no_tables(monkeypatch):
    yield from make_schema(monkeypatch)
