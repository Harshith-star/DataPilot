import csv
import sys
import uuid
from pathlib import Path

import psycopg2
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import load


@pytest.fixture(scope="session")
def spark():
    return load.get_spark()


@pytest.fixture
def schema(monkeypatch):
    """A temporary PostgreSQL schema, so tests never touch the saved tables."""
    name = f"test_{uuid.uuid4().hex}"
    monkeypatch.setenv("OLIST_SCHEMA", name)
    yield name
    conn = psycopg2.connect("")
    with conn, conn.cursor() as cur:
        cur.execute(f"DROP SCHEMA IF EXISTS {name} CASCADE")
    conn.close()


D = "2017-05-01 10:00:00"
E = "2017-06-01 00:00:00"
GOOD = {  # two correct orders; every test starts from these
    "orders": [["o1", "c1", "delivered", D, "2017-05-01 11:00:00", "2017-05-02 09:00:00", "2017-05-05 09:00:00", E],
               ["o2", "c2", "delivered", D, "2017-05-01 11:00:00", "2017-05-02 09:00:00", "2017-05-05 09:00:00", E]],
    "order_items": [["o1", 1, "p1", "s1", E, "10.00", "1.50"], ["o1", 2, "p1", "s1", E, "10.00", "1.50"],
                    ["o1", 3, "p2", "s2", E, "5.25", "0.25"], ["o2", 1, "p2", "s2", E, "100.00", "9.99"]],
    "payments": [["o1", 1, "voucher", 1, "8.50"], ["o1", 2, "credit_card", 3, "20.00"], ["o2", 1, "boleto", 1, "109.99"]],
    "customers": [["c1", "u1", "01001", "sao paulo", "SP"], ["c2", "u2", "20000", "rio de janeiro", "RJ"]],
    "products": [["p1", "toys", 10, 20, 1, 300, 10, 10, 10], ["p2", "books", 10, 20, 1, 1000, 10, 10, 10]],
    "sellers": [["s1", "01001", "sao paulo", "SP"], ["s2", "20000", "rio de janeiro", "RJ"]],
}


@pytest.fixture
def write(tmp_path):
    """write(orders=[extra rows], ...) makes the six files: GOOD plus the extra rows."""
    def write(**extra):
        for table, (file, columns, _) in load.TABLES.items():
            names = [c.split()[0] for c in columns.replace(load.MONEY, "decimal").split(",")]
            with open(tmp_path / file, "w", newline="", encoding="utf-8") as f:
                csv.writer(f, quoting=csv.QUOTE_NONNUMERIC).writerow(names)
                csv.writer(f).writerows(GOOD[table] + extra.get(table, []))
        return str(tmp_path)
    return write


@pytest.fixture
def query(schema):
    def query(sql):
        conn = load.connect()
        with conn, conn.cursor() as cur:
            cur.execute(sql)
            rows = cur.fetchall()
        conn.close()
        return rows
    return query
