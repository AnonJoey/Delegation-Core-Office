import os
import sqlite3
from pathlib import Path

#: The skills catalog is built on this machine from user-chosen skill folders with
#: `python -m delegation_core.cores.agent_harness.skills.ingester <folder>`.
#: Kept outside the installed package so non-editable reinstalls never erase it.
DEFAULT_DB_PATH = Path(os.environ.get("DELEGATION_CORE_SKILLS_DB")
                       or Path.home() / ".delegation_core" / "skills.db")

_INITIALIZED_DBS: set[str] = set()


def get_connection(db_path: str = None) -> sqlite3.Connection:
    """Open the skills catalog and ensure its schema exists (empty catalog != error)."""
    path = Path(db_path or DEFAULT_DB_PATH).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    key = str(path)
    need_init = not path.exists() or path.stat().st_size < 4096
    conn = sqlite3.connect(key)
    conn.row_factory = sqlite3.Row
    if need_init:
        init_db(conn)
        _INITIALIZED_DBS.add(key)
    elif key not in _INITIALIZED_DBS:
        try:
            row = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='skills'"
            ).fetchone()
            if not row:
                init_db(conn)
            else:
                idx = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_skills_repo_chars'"
                ).fetchone()
                if not idx:
                    with conn:
                        conn.execute(
                            "CREATE INDEX IF NOT EXISTS idx_skills_repo_chars ON skills(source_repo, char_count);"
                        )
            _INITIALIZED_DBS.add(key)
        except sqlite3.DatabaseError:
            pass
    return conn


def init_db(conn: sqlite3.Connection):
    with conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS skills (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_repo TEXT NOT NULL,
            title TEXT NOT NULL,
            rel_path TEXT NOT NULL,
            category TEXT,
            content TEXT NOT NULL,
            char_count INTEGER,
            indexed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)
        conn.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS skills_fts USING fts5(
            title,
            category,
            content,
            content='skills',
            content_rowid='id'
        );
        """)
        conn.execute("""
        CREATE TRIGGER IF NOT EXISTS skills_ai AFTER INSERT ON skills BEGIN
            INSERT INTO skills_fts(rowid, title, category, content)
            VALUES (new.id, new.title, new.category, new.content);
        END;
        """)
        conn.execute("""
        CREATE TRIGGER IF NOT EXISTS skills_ad AFTER DELETE ON skills BEGIN
            INSERT INTO skills_fts(skills_fts, rowid, title, category, content)
            VALUES ('delete', old.id, old.title, old.category, old.content);
        END;
        """)
        conn.execute("""
        CREATE TRIGGER IF NOT EXISTS skills_au AFTER UPDATE ON skills BEGIN
            INSERT INTO skills_fts(skills_fts, rowid, title, category, content)
            VALUES ('delete', old.id, old.title, old.category, old.content);
            INSERT INTO skills_fts(rowid, title, category, content)
            VALUES (new.id, new.title, new.category, new.content);
        END;
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_skills_repo_chars ON skills(source_repo, char_count);"
        )
