"""
Persistence for resume versions and optimization sessions.

Supabase when configured (see supabase/migrations/001_resume_optimizer.sql),
otherwise a local SQLite file for development. Every read and write is filtered
by user_id.
"""
import json
import logging
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

import httpx

from backend.core import config

logger = logging.getLogger(__name__)

VERSIONS, SESSIONS, DRAFTS = "resume_versions", "optimization_sessions", "resume_drafts"
_TABLES = (VERSIONS, SESSIONS)
REQUIRED_TABLES = (VERSIONS, SESSIONS, DRAFTS)
# Which migration creates each table: written to the server log (never shown to users) when one is missing.
TABLE_MIGRATION = {VERSIONS: "001_resume_optimizer.sql", SESSIONS: "001_resume_optimizer.sql",
                   DRAFTS: "003_resume_builder_v2.sql"}
SETUP_MESSAGE = ("Resume Builder storage is not set up. An administrator must run the database migrations "
                 "listed in docs/RESUME_BUILDER_DATABASE_SETUP.md.")
DRAFT_COLUMNS = ("id", "user_id", "base_version_id", "client_key", "name", "data", "revision", "status",
                 "finalized_version_id", "created_at", "updated_at", "last_autosave_at")


class StoreError(RuntimeError):
    pass


class SchemaMissingError(StoreError):
    """A required table or column does not exist: a migration has not been applied."""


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
            db.execute("create table if not exists resume_drafts (id text primary key, user_id text not null, "
                       "base_version_id text, client_key text, name text not null, data text not null, "
                       "revision integer not null default 1, status text not null default 'active', "
                       "finalized_version_id text, created_at text not null, updated_at text not null, "
                       "last_autosave_at text)")
            db.execute("create unique index if not exists resume_drafts_key on resume_drafts (user_id, client_key) "
                       "where client_key is not null")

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

    def list(self, table, user_id, limit: int = 200, offset: int = 0) -> List[Dict]:
        with closing(self._connect()) as db:
            rows = db.execute(f"select * from {table} where user_id=? order by created_at desc, id limit ? offset ?",
                              (user_id, limit, offset)).fetchall()
        return [self._record(r) for r in rows]

    # ----- drafts
    @staticmethod
    def _draft(row) -> Dict:
        draft = dict(zip(DRAFT_COLUMNS, row))
        draft["data"] = json.loads(draft["data"])
        return draft

    def draft_insert(self, draft: Dict) -> None:
        values = [json.dumps(draft[c]) if c == "data" else draft.get(c) for c in DRAFT_COLUMNS]
        with closing(self._connect()) as db, db:
            db.execute(f"insert into resume_drafts ({','.join(DRAFT_COLUMNS)}) values ({','.join('?' * len(DRAFT_COLUMNS))})",
                       values)

    def draft_get(self, draft_id, user_id) -> Optional[Dict]:
        with closing(self._connect()) as db:
            row = db.execute(f"select {','.join(DRAFT_COLUMNS)} from resume_drafts where id=? and user_id=?",
                             (draft_id, user_id)).fetchone()
        return self._draft(row) if row else None

    def draft_by_key(self, user_id, client_key) -> Optional[Dict]:
        with closing(self._connect()) as db:
            row = db.execute(f"select {','.join(DRAFT_COLUMNS)} from resume_drafts where user_id=? and client_key=?",
                             (user_id, client_key)).fetchone()
        return self._draft(row) if row else None

    def draft_list(self, user_id, status="active", limit=50, offset=0, base_version_id=None) -> List[Dict]:
        sql, args = "select {} from resume_drafts where user_id=? and status=?", [user_id, status]
        if base_version_id:
            sql, args = sql + " and base_version_id=?", args + [base_version_id]
        with closing(self._connect()) as db:
            rows = db.execute(sql.format(",".join(DRAFT_COLUMNS)) + " order by updated_at desc, id limit ? offset ?",
                              args + [limit, offset]).fetchall()
        return [self._draft(r) for r in rows]

    def draft_update(self, draft_id, user_id, expected_revision, fields: Dict, status="active") -> Optional[Dict]:
        """Apply fields only if the revision and status still match. None means it did not match."""
        fields = {**fields, "revision": expected_revision + 1}
        names = list(fields)
        values = [json.dumps(fields[n]) if n == "data" else fields[n] for n in names]
        with closing(self._connect()) as db, db:
            cursor = db.execute(
                f"update resume_drafts set {','.join(n + '=?' for n in names)} "
                "where id=? and user_id=? and revision=? and status=?",
                values + [draft_id, user_id, expected_revision, status])
            if cursor.rowcount != 1:
                return None
        return self.draft_get(draft_id, user_id)

    def draft_delete(self, draft_id, user_id) -> bool:
        with closing(self._connect()) as db, db:
            return db.execute("delete from resume_drafts where id=? and user_id=?", (draft_id, user_id)).rowcount == 1

    def draft_count(self, user_id) -> int:
        with closing(self._connect()) as db:
            return db.execute("select count(*) from resume_drafts where user_id=? and status='active'",
                              (user_id,)).fetchone()[0]

    def missing_tables(self) -> List[str]:
        return []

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
            try:
                detail = exc.response.json().get("code", "")
            except ValueError:
                detail = ""
            # Operators need the table and error code; ordinary users only get the setup message.
            logger.error("Supabase %s on %s failed: status=%s code=%s", method, table, code, detail)
            if code == 404 or detail in ("PGRST205", "42P01", "42703", "PGRST204"):
                logger.error("Schema missing for table %s: run supabase/migrations/%s (order: 001, 002, 003, 004)",
                             table, TABLE_MIGRATION.get(table, "the matching migration"))
                raise SchemaMissingError(SETUP_MESSAGE) from exc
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

    def list(self, table, user_id, limit: int = 200, offset: int = 0):
        return self._call("GET", table, params={"user_id": f"eq.{user_id}", "order": "created_at.desc,id.asc",
                                                "limit": str(limit), "offset": str(offset)})

    # ----- drafts
    def draft_insert(self, draft: Dict) -> None:
        self._call("POST", DRAFTS, json={c: draft.get(c) for c in DRAFT_COLUMNS})

    def draft_get(self, draft_id, user_id):
        rows = self._call("GET", DRAFTS, params={"id": f"eq.{draft_id}", "user_id": f"eq.{user_id}"})
        return rows[0] if rows else None

    def draft_by_key(self, user_id, client_key):
        rows = self._call("GET", DRAFTS, params={"user_id": f"eq.{user_id}", "client_key": f"eq.{client_key}"})
        return rows[0] if rows else None

    def draft_list(self, user_id, status="active", limit=50, offset=0, base_version_id=None):
        params = {"user_id": f"eq.{user_id}", "status": f"eq.{status}", "order": "updated_at.desc,id.asc",
                  "limit": str(limit), "offset": str(offset)}
        if base_version_id:
            params["base_version_id"] = f"eq.{base_version_id}"
        return self._call("GET", DRAFTS, params=params)

    def draft_update(self, draft_id, user_id, expected_revision, fields, status="active"):
        rows = self._call("PATCH", DRAFTS, params={
            "id": f"eq.{draft_id}", "user_id": f"eq.{user_id}", "revision": f"eq.{expected_revision}",
            "status": f"eq.{status}"}, json={**fields, "revision": expected_revision + 1})
        return rows[0] if rows else None

    def draft_delete(self, draft_id, user_id) -> bool:
        return bool(self._call("DELETE", DRAFTS, params={"id": f"eq.{draft_id}", "user_id": f"eq.{user_id}"}))

    def draft_count(self, user_id) -> int:
        return len(self._call("GET", DRAFTS, params={"user_id": f"eq.{user_id}", "status": "eq.active",
                                                     "select": "id", "limit": "1000"}))

    def missing_tables(self) -> List[str]:
        missing = []
        for table in REQUIRED_TABLES:
            try:
                self._call("GET", table, params={"select": "id", "limit": "1"})
            except SchemaMissingError:
                missing.append(table)
        return missing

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
