"""
Persistence for resume versions and optimization sessions.

Supabase when configured (see supabase/migrations/001_resume_optimizer.sql),
otherwise a local SQLite file for development. Every read and write is filtered
by user_id.
"""
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

import httpx

from backend.core import config

VERSIONS, SESSIONS = "resume_versions", "optimization_sessions"
_TABLES = (VERSIONS, SESSIONS)


class StoreError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SQLiteStore:
    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            for table in _TABLES:
                db.execute(f"create table if not exists {table} (id text primary key, user_id text not null, "
                           "parent_id text, applied integer not null default 0, data text not null, "
                           "created_at text not null)")

    def _connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @staticmethod
    def _record(row) -> Dict:
        return {"id": row[0], "user_id": row[1], "parent_id": row[2], "applied": bool(row[3]),
                "data": json.loads(row[4]), "created_at": row[5]}

    def insert(self, table, record_id, user_id, data, parent_id=None):
        with closing(self._connect()) as db, db:
            db.execute(f"insert into {table} values (?,?,?,0,?,?)",
                       (record_id, user_id, parent_id, json.dumps(data), _now()))

    def get(self, table, record_id, user_id) -> Optional[Dict]:
        with closing(self._connect()) as db:
            row = db.execute(f"select * from {table} where id=? and user_id=?", (record_id, user_id)).fetchone()
        return self._record(row) if row else None

    def list(self, table, user_id) -> List[Dict]:
        with closing(self._connect()) as db:
            rows = db.execute(f"select * from {table} where user_id=? order by created_at desc limit 200",
                              (user_id,)).fetchall()
        return [self._record(r) for r in rows]

    def update(self, table, record_id, user_id, data):
        with closing(self._connect()) as db, db:
            db.execute(f"update {table} set data=? where id=? and user_id=?",
                       (json.dumps(data), record_id, user_id))

    def set_applied(self, table, record_id, user_id, value: bool) -> bool:
        """Atomically flip the flag; False if it already had that value."""
        with closing(self._connect()) as db, db:
            cursor = db.execute(f"update {table} set applied=? where id=? and user_id=? and applied=?",
                                (int(value), record_id, user_id, int(not value)))
            return cursor.rowcount == 1

    def delete(self, table, record_id, user_id):
        with closing(self._connect()) as db, db:
            db.execute(f"delete from {table} where id=? and user_id=?", (record_id, user_id))


class SupabaseStore:
    def __init__(self, url: str, key: str):
        self.base = f"{url.rstrip('/')}/rest/v1"
        self.headers = {"apikey": key, "Authorization": f"Bearer {key}", "Prefer": "return=representation"}

    def _call(self, method, table, **kwargs) -> List[Dict]:
        try:
            response = httpx.request(method, f"{self.base}/{table}", headers=self.headers, timeout=15, **kwargs)
            response.raise_for_status()
            return response.json() if response.content else []
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            hint = {401: "the key was rejected; use the service-role key as SUPABASE_KEY",
                    403: "access was refused; use the service-role key as SUPABASE_KEY",
                    404: "a table is missing; run supabase/migrations/001_resume_optimizer.sql"}.get(
                code, "see the Supabase logs")
            raise StoreError(f"Optimizer storage returned {code}: {hint}.") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise StoreError("Optimizer storage could not be reached. Check SUPABASE_URL and the network.") from exc

    def insert(self, table, record_id, user_id, data, parent_id=None):
        self._call("POST", table, json={"id": record_id, "user_id": user_id, "parent_id": parent_id,
                                        "data": data, "created_at": _now()})

    def get(self, table, record_id, user_id):
        rows = self._call("GET", table, params={"id": f"eq.{record_id}", "user_id": f"eq.{user_id}"})
        return rows[0] if rows else None

    def list(self, table, user_id):
        return self._call("GET", table, params={"user_id": f"eq.{user_id}", "order": "created_at.desc",
                                                "limit": "200"})

    def update(self, table, record_id, user_id, data):
        self._call("PATCH", table, params={"id": f"eq.{record_id}", "user_id": f"eq.{user_id}"}, json={"data": data})

    def set_applied(self, table, record_id, user_id, value):
        return bool(self._call("PATCH", table, params={
            "id": f"eq.{record_id}", "user_id": f"eq.{user_id}",
            "applied": f"eq.{str(not value).lower()}"}, json={"applied": value}))

    def delete(self, table, record_id, user_id):
        self._call("DELETE", table, params={"id": f"eq.{record_id}", "user_id": f"eq.{user_id}"})


def get_store():
    if config.SUPABASE_URL and config.SUPABASE_KEY:
        return SupabaseStore(config.SUPABASE_URL, config.SUPABASE_KEY)
    default = Path(__file__).resolve().parents[2] / "local_data" / "optimizer.db"
    return SQLiteStore(os.getenv("OPTIMIZER_DB", str(default)))
