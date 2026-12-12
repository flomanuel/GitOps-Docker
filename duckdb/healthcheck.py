"""End-to-end check: authenticates with the internal token that server.py writes and runs a query."""

import sys
from pathlib import Path

import duckdb

token = Path("/tmp/quack-healthcheck-token").read_text().strip()
con = duckdb.connect(
    ":memory:",
    config={"extension_directory": "/opt/duckdb/extensions", "threads": 1, "memory_limit": "256MB"},
)
con.load_extension("quack")
row = con.execute(f"FROM quack_query('quack:localhost:9494', 'SELECT 42', token = '{token}')").fetchone()
sys.exit(0 if row and row[0] == 42 else 1)
