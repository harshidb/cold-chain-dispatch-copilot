"""Database access: a locked-down reader for the agent and an append-only audit log."""
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from src.seed import DATA_DIR

FLEET_DB = DATA_DIR / "fleet.db"
AUDIT_DB = DATA_DIR / "audit.db"
MAX_ROWS = 50
QUERY_TIMEOUT_S = 3

# Everything not listed here (writes, ATTACH, PRAGMA, recursive CTEs) is refused by SQLite itself.
_ALLOWED = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}


def read_fleet(sql: str, params: tuple = (), max_rows: int | None = None) -> tuple[list[str], list[tuple]]:
    """Run one read-only query on fleet.db. Raises sqlite3.Error if it is refused."""
    with closing(sqlite3.connect(f"{Path(FLEET_DB).as_uri()}?mode=ro", uri=True)) as conn:
        conn.set_authorizer(
            lambda action, *_: sqlite3.SQLITE_OK if action in _ALLOWED else sqlite3.SQLITE_DENY
        )
        deadline = time.monotonic() + QUERY_TIMEOUT_S
        conn.set_progress_handler(lambda: time.monotonic() > deadline, 10_000)
        cursor = conn.execute(sql, params)
        rows = cursor.fetchall() if max_rows is None else cursor.fetchmany(max_rows)
        return [c[0] for c in cursor.description or []], rows


def _audit_conn() -> sqlite3.Connection:
    Path(AUDIT_DB).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(AUDIT_DB)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            logged_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            session_id TEXT NOT NULL, event TEXT NOT NULL, tool TEXT, content TEXT NOT NULL
        );
        CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log
            BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
        CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log
            BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
    """)
    return conn


def write_audit(session_id: str, event: str, content: str, tool: str | None = None) -> None:
    with closing(_audit_conn()) as conn, conn:
        conn.execute(
            "INSERT INTO audit_log (session_id, event, tool, content) VALUES (?,?,?,?)",
            (session_id, event, tool, content),
        )


def read_audit(limit: int = 500) -> tuple[list[str], list[tuple]]:
    with closing(_audit_conn()) as conn:
        cursor = conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,))
        return [c[0] for c in cursor.description], cursor.fetchall()
