import os
import re
from typing import Any, Dict, List, Optional, Tuple

from ..db import DEFAULT_DB_PATH, get_connection

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


def _sanitize_fts5_query(query: str, join_op: str = " ") -> str:
    tokens = _TOKEN_RE.findall(query or "")
    if not tokens:
        return '""'
    return join_op.join(f'"{t}"' for t in tokens)


class SkillsRegistry:
    def __init__(self, db_path: str = None):
        self.db_path = db_path
        self._stats_cache: Optional[Tuple[Tuple[str, int, int], Dict[str, Any]]] = None

    def search(self, query: str, limit: int = 10) -> List[Dict[str, Any]]:
        conn = get_connection(self.db_path)
        try:
            cursor = conn.cursor()
            if not _TOKEN_RE.findall(query or ""):
                # With an empty query, list skills ordered by title so the Skills tab opens populated.
                cursor.execute(
                    """
                    SELECT id, source_repo, title, category, rel_path, char_count,
                           substr(content, 1, 150) as snippet
                    FROM skills
                    ORDER BY title COLLATE NOCASE, id
                    LIMIT ?
                    """,
                    (limit,),
                )
                return [dict(row) for row in cursor.fetchall()]
            sql = """
            SELECT s.id, s.source_repo, s.title, s.category, s.rel_path, s.char_count,
                   snippet(skills_fts, 2, '<b>', '</b>', '...', 20) as snippet
            FROM skills_fts f
            JOIN skills s ON f.rowid = s.id
            WHERE skills_fts MATCH ?
            ORDER BY rank
            LIMIT ?
            """
            try:
                fts_and = _sanitize_fts5_query(query, " ")
                cursor.execute(sql, (fts_and, limit))
                rows = [dict(row) for row in cursor.fetchall()]
                if rows:
                    return rows
                fts_or = _sanitize_fts5_query(query, " OR ")
                if fts_or != fts_and:
                    cursor.execute(sql, (fts_or, limit))
                    rows = [dict(row) for row in cursor.fetchall()]
                return rows
            except Exception:
                sql_fallback = """
                SELECT id, source_repo, title, category, rel_path, char_count,
                       substr(content, 1, 150) as snippet
                FROM skills
                WHERE title LIKE ? OR content LIKE ?
                LIMIT ?
                """
                pattern = f"%{query}%"
                cursor.execute(sql_fallback, (pattern, pattern, limit))
                return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()

    def get_by_id(self, skill_id: int) -> Optional[Dict[str, Any]]:
        conn = get_connection(self.db_path)
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM skills WHERE id = ?", (skill_id,))
            row = cursor.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def get_by_title(self, title: str) -> Optional[Dict[str, Any]]:
        conn = get_connection(self.db_path)
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM skills WHERE title LIKE ? LIMIT 1", (f"%{title}%",))
            row = cursor.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    @staticmethod
    def _stats_sig(target_path: str) -> Optional[Tuple[str, int, int, int, int]]:
        try:
            st = os.stat(target_path)
        except OSError:
            return None
        try:
            wst = os.stat(target_path + "-wal")
            wal_mtime, wal_size = wst.st_mtime_ns, wst.st_size
        except OSError:
            wal_mtime, wal_size = 0, 0
        return (target_path, st.st_mtime_ns, st.st_size, wal_mtime, wal_size)

    def get_stats(self) -> Dict[str, Any]:
        target_path = os.path.abspath(str(self.db_path or DEFAULT_DB_PATH))
        sig = self._stats_sig(target_path)
        if sig is not None and self._stats_cache is not None and self._stats_cache[0] == sig:
            return dict(self._stats_cache[1])

        conn = get_connection(self.db_path)
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT source_repo, count(*), sum(char_count) FROM skills INDEXED BY idx_skills_repo_chars GROUP BY source_repo"
                if sig is not None
                else "SELECT source_repo, count(*), sum(char_count) FROM skills GROUP BY source_repo"
            )
            rows = cursor.fetchall()
            res = {
                row[0]: {"count": row[1], "total_chars": row[2]}
                for row in rows
            }
            sig2 = self._stats_sig(target_path)
            if sig2 is not None:
                self._stats_cache = (sig2, res)
            return res
        except Exception:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT source_repo, count(*), sum(char_count) FROM skills GROUP BY source_repo"
            )
            rows = cursor.fetchall()
            return {
                row[0]: {"count": row[1], "total_chars": row[2]}
                for row in rows
            }
        finally:
            conn.close()
