"""Run the real SQL migrations on a REAL PostgreSQL server (started locally with the `pgserver` package) and
check repeatability, partial application, constraints, rollback and row-level security.

What this proves: the SQL is valid PostgreSQL, behaves as documented, and its RLS policies isolate users.
What it does NOT prove: that the same SQL works on a Supabase project. Supabase's `auth.uid()` is imitated here by
a small shim that reads the JWT subject from a session setting. Use scripts/verify_supabase_staging.py for staging.
Skipped automatically if `pgserver`/`psycopg2` are not installed."""
import uuid
from pathlib import Path

import pytest

pgserver = pytest.importorskip("pgserver")
psycopg2 = pytest.importorskip("psycopg2")

pytestmark = pytest.mark.postgres_local
SQL = Path(__file__).resolve().parents[2] / "supabase"
ORDER = ["001_resume_optimizer", "002_analyses", "003_resume_builder_v2", "004_resume_builder_hardening"]

SHIM = """
create schema if not exists auth;
create or replace function auth.uid() returns uuid language sql stable as
  $$ select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
do $$ begin
  if not exists (select from pg_roles where rolname = 'authenticated') then create role authenticated nologin; end if;
  if not exists (select from pg_roles where rolname = 'anon') then create role anon nologin; end if;
end $$;
create table if not exists public.analyses_placeholder (x int);
drop table public.analyses_placeholder;
"""


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    srv = pgserver.get_server(tmp_path_factory.mktemp("pg"), cleanup_mode="stop")
    yield srv
    srv.cleanup()


@pytest.fixture()
def db(server):
    name = "t" + uuid.uuid4().hex[:10]
    admin = psycopg2.connect(server.get_uri())
    admin.autocommit = True
    admin.cursor().execute(f"create database {name}")
    conn = psycopg2.connect(server.get_uri(name))
    conn.autocommit = True
    conn.cursor().execute(SHIM)
    yield conn
    conn.close()
    admin.cursor().execute(f"drop database {name} with (force)")
    admin.close()


def apply(conn, *names, folder="migrations"):
    for name in names:
        conn.cursor().execute((SQL / folder / f"{name}.sql").read_text())


def grant(conn):
    conn.cursor().execute("grant usage on schema public to authenticated, anon; "
                          "grant select, insert, update, delete on all tables in schema public to authenticated")


def as_user(conn, user):
    cur = conn.cursor()
    cur.execute("reset role")
    cur.execute("set role authenticated")
    cur.execute("select set_config('request.jwt.claim.sub', %s, false)", (user,))
    return cur


def test_migrations_apply_in_order_and_are_repeatable(db):
    apply(db, *ORDER)
    apply(db, *ORDER)                                    # a second run changes nothing and does not fail
    cur = db.cursor()
    cur.execute("select count(*) from pg_tables where schemaname='public' and tablename in "
                "('resume_versions','optimization_sessions','analyses','resume_drafts','app_migrations')")
    assert cur.fetchone()[0] == 5
    cur.execute("select name from public.app_migrations order by name")
    assert [r[0] for r in cur.fetchall()] == ORDER
    cur.execute("select count(*) from pg_indexes where indexname in ('resume_versions_parent','resume_drafts_user_key')")
    assert cur.fetchone()[0] == 2


def test_out_of_order_or_partial_application_fails_with_a_clear_message_and_changes_nothing(db):
    with pytest.raises(psycopg2.Error) as exc:
        apply(db, "003_resume_builder_v2")
    assert "001_resume_optimizer.sql first" in str(exc.value)
    apply(db, "001_resume_optimizer")
    with pytest.raises(psycopg2.Error) as exc:
        apply(db, "004_resume_builder_hardening")
    assert "003_resume_builder_v2.sql first" in str(exc.value)
    cur = db.cursor()
    cur.execute("select to_regclass('public.resume_drafts'), to_regclass('public.app_migrations')")
    assert cur.fetchone() == (None, None)
    apply(db, "003_resume_builder_v2", "004_resume_builder_hardening")      # then it completes normally


def test_existing_rows_survive_the_new_migrations(db):
    apply(db, "001_resume_optimizer")
    cur = db.cursor()
    cur.execute("insert into public.resume_versions (id, user_id, data) values ('v1', 'u', '{\"name\": \"old\"}')")
    apply(db, "002_analyses", "003_resume_builder_v2", "004_resume_builder_hardening")
    cur.execute("select data->>'name' from public.resume_versions where id='v1'")
    assert cur.fetchone()[0] == "old"


def test_draft_constraints_and_unique_client_key(db):
    apply(db, *ORDER)
    cur = db.cursor()
    cur.execute("insert into public.resume_drafts (id, user_id, name, data, client_key) values ('d1','u','n','{}','k')")
    with pytest.raises(psycopg2.errors.UniqueViolation):
        cur.execute("insert into public.resume_drafts (id, user_id, name, data, client_key) values ('d2','u','n','{}','k')")
    cur.execute("insert into public.resume_drafts (id, user_id, name, data, client_key) values ('d3','other','n','{}','k')")
    with pytest.raises(psycopg2.errors.CheckViolation):
        cur.execute("insert into public.resume_drafts (id, user_id, name, data, revision) values ('d4','u','n','{}',0)")
    with pytest.raises(psycopg2.errors.CheckViolation):
        cur.execute("insert into public.resume_drafts (id, user_id, name, data, status) values ('d5','u','n','{}','weird')")
    cur.execute("update public.resume_drafts set name='x' where id='d1'")           # trigger touches updated_at
    cur.execute("select updated_at > created_at from public.resume_drafts where id='d1'")
    assert cur.fetchone()[0] is True


def test_version_deletion_cascades_to_children_but_drafts_keep_their_rows(db):
    apply(db, *ORDER)
    cur = db.cursor()
    cur.execute("insert into public.resume_versions (id, user_id, data) values ('p','u','{}')")
    cur.execute("insert into public.resume_versions (id, user_id, parent_id, data) values ('c','u','p','{}')")
    cur.execute("insert into public.resume_drafts (id, user_id, name, data, base_version_id) values ('d','u','n','{}','p')")
    cur.execute("delete from public.resume_versions where id='p'")
    cur.execute("select count(*) from public.resume_versions")
    assert cur.fetchone()[0] == 0
    cur.execute("select base_version_id from public.resume_drafts where id='d'")
    assert cur.fetchone()[0] is None


def test_row_level_security_isolates_two_users(db):
    apply(db, *ORDER)
    grant(db)
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    mine = as_user(db, a)
    mine.execute("insert into public.resume_drafts (id, user_id, name, data) values ('da', %s, 'A draft', '{}')", (a,))
    mine.execute("select count(*) from public.resume_drafts")
    assert mine.fetchone()[0] == 1
    other = as_user(db, b)
    other.execute("select count(*) from public.resume_drafts")
    assert other.fetchone()[0] == 0                                                   # cannot read A's row
    other.execute("update public.resume_drafts set name='hacked' where id='da'")
    assert other.rowcount == 0                                                        # cannot update it
    other.execute("delete from public.resume_drafts where id='da'")
    assert other.rowcount == 0                                                        # cannot delete it
    with pytest.raises(psycopg2.errors.InsufficientPrivilege):                        # cannot plant a row as A
        other.execute("insert into public.resume_drafts (id, user_id, name, data) values ('x', %s, 'n', '{}')", (a,))
    mine = as_user(db, a)
    mine.execute("select name from public.resume_drafts where id='da'")
    assert mine.fetchone()[0] == "A draft"
    anon = db.cursor()
    anon.execute("reset role")
    anon.execute("set role anon")
    with pytest.raises(psycopg2.errors.InsufficientPrivilege):                        # anon has no table access at all
        anon.execute("select * from public.resume_drafts")


def test_clients_cannot_write_versions_and_the_ledger_is_closed(db):
    apply(db, *ORDER)
    grant(db)
    a = str(uuid.uuid4())
    cur = as_user(db, a)
    with pytest.raises(psycopg2.errors.InsufficientPrivilege):                        # no insert policy on versions
        cur.execute("insert into public.resume_versions (id, user_id, data) values ('v', %s, '{}')", (a,))
    cur = as_user(db, a)
    cur.execute("select count(*) from public.app_migrations")
    assert cur.fetchone()[0] == 0                                                     # RLS on, no policy: nothing visible


def test_rollback_scripts_remove_only_what_they_add_and_keep_saved_versions(db):
    apply(db, *ORDER)
    cur = db.cursor()
    cur.execute("insert into public.resume_versions (id, user_id, data) values ('keep','u','{}')")
    apply(db, "rollback_004", folder="rollback")
    cur.execute("select to_regclass('public.app_migrations'), to_regclass('public.resume_drafts')")
    ledger, drafts = cur.fetchone()
    assert ledger is None and drafts is not None
    apply(db, "rollback_003", folder="rollback")
    cur.execute("select to_regclass('public.resume_drafts')")
    assert cur.fetchone()[0] is None
    cur.execute("select count(*) from public.resume_versions where id='keep'")
    assert cur.fetchone()[0] == 1
    apply(db, "003_resume_builder_v2", "004_resume_builder_hardening")                # and it can be re-applied
