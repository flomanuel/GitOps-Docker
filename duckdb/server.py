"""DuckDB Quack server: attaches every data/*.duckdb and serves them with per-client tokens.

quack_serve() only starts the listener in the background, so this process stays alive, restarts
itself if a client stops the server over RPC (CALL quack_stop), and checkpoints on SIGTERM so the
nightly backup (which stops this container) archives consistent files.
https://duckdb.org/docs/2.0/quack/security.html
"""

import hashlib
import os
import re
import secrets
import signal
import sys
import threading
from pathlib import Path

import duckdb

ROOT = Path(os.environ.get("DUCKDB_ROOT", "/srv/duckdb"))
DATA_DIR = ROOT / "data"
TMP_DIR = ROOT / "tmp"
EXTENSION_DIR = "/opt/duckdb/extensions"
LISTEN_URI = "quack:0.0.0.0:9494"
HEALTHCHECK_TOKEN_FILE = Path("/tmp/quack-healthcheck-token")
HEALTHCHECK_CLIENT = "_healthcheck"
WATCHDOG_INTERVAL_S = 15
MIN_TOKEN_LENGTH = 32
CLIENT_NAME = re.compile(r"[A-Za-z0-9_.-]+")
CATALOG_NAME = re.compile(r"[A-Za-z0-9_-]+")
# Built-in catalog names. DuckDB identifiers are case-insensitive.
RESERVED_CATALOGS = {"memory", "system", "temp", "main"}

stop_requested = threading.Event()


def log(message: str) -> None:
    print(f"[duckdb-quack] {message}", flush=True)


def sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def sql_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def parse_tokens(raw: str) -> dict[str, str]:
    """QUACK_TOKENS is "name:token,name:token". Never echo the tokens themselves."""
    tokens: dict[str, str] = {}
    for position, entry in enumerate(e.strip() for e in raw.split(",")):
        if not entry:
            continue
        name, separator, token = (part.strip() for part in entry.partition(":"))
        if not separator or not CLIENT_NAME.fullmatch(name):
            sys.exit(f"QUACK_TOKENS: entry {position + 1} is not name:token with name matching {CLIENT_NAME.pattern}")
        if name == HEALTHCHECK_CLIENT:
            sys.exit(f"QUACK_TOKENS: client name {HEALTHCHECK_CLIENT} is reserved")
        if name in tokens:
            sys.exit(f"QUACK_TOKENS: client {name} is listed twice")
        if len(token) < MIN_TOKEN_LENGTH:
            sys.exit(f"QUACK_TOKENS: token of client {name} is shorter than {MIN_TOKEN_LENGTH} characters")
        tokens[name] = token
    if not tokens:
        sys.exit("QUACK_TOKENS is empty")
    return tokens


def prepare_directories() -> None:
    try:
        DATA_DIR.mkdir(exist_ok=True)
        TMP_DIR.mkdir(exist_ok=True)
    except PermissionError:
        sys.exit(f"{ROOT} is not writable for uid {os.getuid()}. Is the duckdb-data disk mounted and owned by admin?")


def install_auth(con: duckdb.DuckDBPyConnection, tokens: dict[str, str]) -> None:
    # A real table, not TEMP: the auth callback runs on a fresh server-side connection.
    # Clients can read it (full SQL access), so it holds hashes only.
    con.execute("CREATE TABLE quack_tokens (client_name VARCHAR PRIMARY KEY, token_sha256 VARCHAR NOT NULL)")
    con.executemany(
        "INSERT INTO quack_tokens VALUES (?, ?)",
        [(name, hashlib.sha256(token.encode()).hexdigest()) for name, token in tokens.items()],
    )
    con.execute(
        """
        CREATE MACRO quack_check_client_token(sid, client_token, server_token) AS (
            EXISTS (SELECT 1 FROM quack_tokens WHERE token_sha256 = sha256(client_token))
        )
        """
    )
    con.execute("SET GLOBAL quack_authentication_function = 'quack_check_client_token'")


def attach_databases(con: duckdb.DuckDBPyConnection) -> list[str]:
    attached: list[str] = []
    for path in sorted(DATA_DIR.glob("*.duckdb")):
        name = path.stem
        if not CATALOG_NAME.fullmatch(name):
            log(f"skipping {path.name}: rename it to match {CATALOG_NAME.pattern}.duckdb")
            continue
        if name.lower() in RESERVED_CATALOGS:
            log(f"skipping {path.name}: {name} is a reserved catalog name")
            continue
        if name.lower() in (a.lower() for a in attached):
            log(f"skipping {path.name}: catalog names are case-insensitive and {name} is taken")
            continue
        try:
            con.execute(f"ATTACH {sql_string(str(path))} AS {sql_identifier(name)}")
        except duckdb.Error as error:
            # One unreadable file must not take the others offline.
            log(f"skipping {path.name}: {error}")
            continue
        attached.append(name)
        log(f"attached {path.name} as catalog {name}")
    return attached


def server_running(con: duckdb.DuckDBPyConnection) -> bool:
    return con.execute("SELECT count(*) FROM quack_server_list()").fetchone()[0] > 0


def shutdown(con: duckdb.DuckDBPyConnection, attached: list[str]) -> None:
    try:
        con.execute(f"CALL quack_stop({sql_string(LISTEN_URI)})")
    except duckdb.Error as error:
        log(f"quack_stop failed: {error}")
    for name in attached:
        try:
            con.execute(f"CHECKPOINT {sql_identifier(name)}")
        except duckdb.Error:
            # Transactions of disconnected clients can block a plain checkpoint.
            try:
                con.execute(f"FORCE CHECKPOINT {sql_identifier(name)}")
            except duckdb.Error as error:
                log(f"checkpoint of {name} failed: {error}")
    con.close()
    log("stopped")


def main() -> int:
    tokens = parse_tokens(os.environ.get("QUACK_TOKENS", ""))
    prepare_directories()

    con = duckdb.connect(
        ":memory:",
        config={
            "memory_limit": os.environ.get("DUCKDB_MEMORY_LIMIT", "4GB"),
            "threads": int(os.environ.get("DUCKDB_THREADS", "4")),
            "temp_directory": str(TMP_DIR),
            "extension_directory": EXTENSION_DIR,
        },
    )
    con.load_extension("quack")

    healthcheck_token = secrets.token_hex(32)
    install_auth(con, {**tokens, HEALTHCHECK_CLIENT: healthcheck_token})
    attached = attach_databases(con)

    # The server token is required (>= 4 chars) but unused: the macro above ignores it.
    con.execute(
        f"FROM quack_serve({sql_string(LISTEN_URI)}, token = {sql_string(secrets.token_hex(32))}, "
        "allow_other_hostname = true, disable_ssl = true)"
    ).fetchall()
    HEALTHCHECK_TOKEN_FILE.write_text(healthcheck_token)
    HEALTHCHECK_TOKEN_FILE.chmod(0o600)
    log(f"serving {len(attached)} database(s) on {LISTEN_URI} for clients: {', '.join(sorted(tokens))}")

    signal.signal(signal.SIGTERM, lambda *_: stop_requested.set())
    signal.signal(signal.SIGINT, lambda *_: stop_requested.set())

    exit_code = 0
    while not stop_requested.wait(WATCHDOG_INTERVAL_S):
        if not server_running(con):
            log("server is gone (stopped over RPC?), exiting so Docker restarts it")
            exit_code = 1
            break
    shutdown(con, attached)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
