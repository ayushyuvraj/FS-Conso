"""Dual-mode persistence backend (Local Disk for dev, Neon/Postgres for Vercel serverless).

Automatically activates Postgres persistence when DATABASE_URL or POSTGRES_URL is configured.
Zero external C dependencies: uses pure-Python pg8000 for seamless Vercel Python bundling.
"""

from __future__ import annotations

import json
import os
import ssl
import threading
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse


def _resolve_database_url() -> str:
    for key in ("DATABASE_URL", "POSTGRES_URL", "POSTGRES_PRISMA_URL", "NEON_DATABASE_URL"):
        val = (os.getenv(key) or "").strip().strip("'\"").strip()
        if val:
            return val
    return ""


class StorageBackend:
    """Unified JSON document, binary blob, and serverless session persistence layer."""

    def __init__(self, database_url: Optional[str] = None, driver: Any = None):
        self._explicit_url = database_url
        self._driver = driver
        self._lock = threading.RLock()
        self._conn: Any = None
        self._schema_ready = False

    @property
    def database_url(self) -> str:
        if self._explicit_url is not None:
            return self._explicit_url.strip()
        return _resolve_database_url()

    @property
    def is_remote(self) -> bool:
        return bool(self.database_url)

    def _get_driver(self):
        if self._driver is not None:
            return self._driver
        import pg8000.dbapi
        return pg8000.dbapi

    def _connect_fresh(self):
        url = self.database_url
        parsed = urlparse(url)
        scheme = (parsed.scheme or "").lower()
        if scheme not in ("postgres", "postgresql"):
            raise ValueError(f"Unsupported database scheme '{parsed.scheme}'. Expected postgresql:// or postgres://.")

        user = unquote(parsed.username or "")
        password = unquote(parsed.password or "")
        host = parsed.hostname or "localhost"
        port = parsed.port or 5432
        database = (parsed.path or "/neondb").lstrip("/") or "neondb"

        qs = parse_qs(parsed.query or "")
        sslmode = (qs.get("sslmode", ["require" if "neon.tech" in host or "vercel" in host or "supabase" in host else "prefer"])[0] or "").lower()

        kwargs: Dict[str, Any] = {
            "user": user,
            "password": password,
            "host": host,
            "port": int(port),
            "database": database,
            "timeout": 15,
        }
        if sslmode not in ("disable", "allow"):
            ctx = ssl.create_default_context()
            kwargs["ssl_context"] = ctx

        drv = self._get_driver()
        conn = drv.connect(**kwargs)
        conn.autocommit = True
        return conn

    def _ensure_conn(self):
        if self._conn is None:
            self._conn = self._connect_fresh()
        if not self._schema_ready:
            self._init_schema(self._conn)
            self._schema_ready = True
        return self._conn

    def _init_schema(self, conn) -> None:
        cur = conn.cursor()
        try:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS fs_documents (
                    namespace TEXT NOT NULL,
                    company_id TEXT NOT NULL,
                    doc_key TEXT NOT NULL,
                    data JSONB NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY (namespace, company_id, doc_key)
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS fs_blobs (
                    blob_key TEXT PRIMARY KEY,
                    content BYTEA NOT NULL,
                    content_type TEXT NOT NULL DEFAULT 'application/octet-stream',
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS fs_sessions (
                    session_id TEXT PRIMARY KEY,
                    payload JSONB NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
        finally:
            cur.close()

    def _execute(self, fn):
        """Executes a DB operation with one automatic reconnect on stale connection."""
        with self._lock:
            for attempt in range(2):
                try:
                    conn = self._ensure_conn()
                    return fn(conn)
                except Exception:
                    try:
                        if self._conn is not None:
                            self._conn.close()
                    except Exception:
                        pass
                    self._conn = None
                    self._schema_ready = False
                    if attempt == 1:
                        raise

    @staticmethod
    def _decode_json(val: Any) -> Any:
        if isinstance(val, (dict, list)):
            return val
        if isinstance(val, (bytes, bytearray)):
            val = val.decode("utf-8")
        if isinstance(val, str):
            return json.loads(val)
        return val

    # --- JSON Document Operations ---

    def get_doc(self, namespace: str, company_id: str, doc_key: str) -> Optional[Dict[str, Any]]:
        if not self.is_remote:
            return None
        cid = str(company_id).strip().lower()

        def _op(conn):
            cur = conn.cursor()
            try:
                cur.execute(
                    "SELECT data FROM fs_documents WHERE namespace = %s AND company_id = %s AND doc_key = %s",
                    (namespace, cid, doc_key),
                )
                row = cur.fetchone()
                return self._decode_json(row[0]) if row else None
            finally:
                cur.close()

        return self._execute(_op)

    def put_doc(self, namespace: str, company_id: str, doc_key: str, data: Dict[str, Any]) -> None:
        if not self.is_remote:
            return
        cid = str(company_id).strip().lower()
        payload = json.dumps(data, ensure_ascii=False)

        def _op(conn):
            cur = conn.cursor()
            try:
                cur.execute(
                    """
                    INSERT INTO fs_documents (namespace, company_id, doc_key, data, updated_at)
                    VALUES (%s, %s, %s, %s::jsonb, NOW())
                    ON CONFLICT (namespace, company_id, doc_key)
                    DO UPDATE SET data = EXCLUDED.data, updated_at = NOW()
                    """,
                    (namespace, cid, doc_key, payload),
                )
            finally:
                cur.close()

        self._execute(_op)

    def delete_doc(self, namespace: str, company_id: str, doc_key: str) -> bool:
        if not self.is_remote:
            return False
        cid = str(company_id).strip().lower()

        def _op(conn):
            cur = conn.cursor()
            try:
                cur.execute(
                    "DELETE FROM fs_documents WHERE namespace = %s AND company_id = %s AND doc_key = %s",
                    (namespace, cid, doc_key),
                )
                return (cur.rowcount or 0) > 0
            finally:
                cur.close()

        return bool(self._execute(_op))

    def delete_company_docs(self, company_id: str) -> int:
        if not self.is_remote:
            return 0
        cid = str(company_id).strip().lower()

        def _op(conn):
            cur = conn.cursor()
            try:
                cur.execute("DELETE FROM fs_documents WHERE company_id = %s", (cid,))
                return int(cur.rowcount or 0)
            finally:
                cur.close()

        return int(self._execute(_op))

    def list_docs(self, namespace: str, company_id: Optional[str] = None) -> List[Tuple[str, str, Dict[str, Any]]]:
        if not self.is_remote:
            return []

        def _op(conn):
            cur = conn.cursor()
            try:
                if company_id is not None:
                    cid = str(company_id).strip().lower()
                    cur.execute(
                        "SELECT company_id, doc_key, data FROM fs_documents WHERE namespace = %s AND company_id = %s ORDER BY doc_key",
                        (namespace, cid),
                    )
                else:
                    cur.execute(
                        "SELECT company_id, doc_key, data FROM fs_documents WHERE namespace = %s ORDER BY company_id, doc_key",
                        (namespace,),
                    )
                rows = cur.fetchall()
                return [(r[0], r[1], self._decode_json(r[2])) for r in rows]
            finally:
                cur.close()

        return self._execute(_op)

    def list_company_ids(self) -> List[str]:
        if not self.is_remote:
            return []

        def _op(conn):
            cur = conn.cursor()
            try:
                cur.execute(
                    "SELECT DISTINCT company_id FROM fs_documents WHERE namespace = 'company' AND doc_key = 'profile' ORDER BY company_id"
                )
                return [r[0] for r in cur.fetchall()]
            finally:
                cur.close()

        return self._execute(_op)

    # --- Binary Blob Operations ---

    def put_blob(self, blob_key: str, content: bytes, content_type: str = "application/octet-stream") -> None:
        if not self.is_remote:
            return

        def _op(conn):
            cur = conn.cursor()
            try:
                cur.execute(
                    """
                    INSERT INTO fs_blobs (blob_key, content, content_type, updated_at)
                    VALUES (%s, %s, %s, NOW())
                    ON CONFLICT (blob_key)
                    DO UPDATE SET content = EXCLUDED.content, content_type = EXCLUDED.content_type, updated_at = NOW()
                    """,
                    (blob_key, bytes(content), content_type),
                )
            finally:
                cur.close()

        self._execute(_op)

    def get_blob(self, blob_key: str) -> Optional[bytes]:
        if not self.is_remote:
            return None

        def _op(conn):
            cur = conn.cursor()
            try:
                cur.execute("SELECT content FROM fs_blobs WHERE blob_key = %s", (blob_key,))
                row = cur.fetchone()
                return bytes(row[0]) if row and row[0] is not None else None
            finally:
                cur.close()

        return self._execute(_op)

    def find_blob_by_suffix(self, suffix: str) -> Optional[bytes]:
        if not self.is_remote:
            return None
        safe_suffix = str(suffix or "").replace("%", "").replace("_", "\\_")

        def _op(conn):
            cur = conn.cursor()
            try:
                cur.execute(
                    "SELECT content FROM fs_blobs WHERE blob_key LIKE %s ESCAPE '\\' ORDER BY updated_at DESC LIMIT 1",
                    (f"%{safe_suffix}",),
                )
                row = cur.fetchone()
                return bytes(row[0]) if row and row[0] is not None else None
            finally:
                cur.close()

        return self._execute(_op)

    # --- Serverless Session Operations ---

    def get_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        if not self.is_remote or not session_id:
            return None

        def _op(conn):
            cur = conn.cursor()
            try:
                cur.execute("SELECT payload FROM fs_sessions WHERE session_id = %s", (session_id,))
                row = cur.fetchone()
                return self._decode_json(row[0]) if row else None
            finally:
                cur.close()

        return self._execute(_op)

    def put_session(self, session_id: str, payload: Dict[str, Any]) -> None:
        if not self.is_remote or not session_id:
            return
        raw = json.dumps(payload, ensure_ascii=False)

        def _op(conn):
            cur = conn.cursor()
            try:
                cur.execute(
                    """
                    INSERT INTO fs_sessions (session_id, payload, updated_at)
                    VALUES (%s, %s::jsonb, NOW())
                    ON CONFLICT (session_id)
                    DO UPDATE SET payload = EXCLUDED.payload, updated_at = NOW()
                    """,
                    (session_id, raw),
                )
            finally:
                cur.close()

        self._execute(_op)


storage_backend = StorageBackend()
