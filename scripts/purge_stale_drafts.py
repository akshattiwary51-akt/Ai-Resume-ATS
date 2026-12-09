"""Retention for the local SQLite store: remove old working drafts. Dry run unless --apply.

Saved resume versions and analyses are NEVER touched; users delete those themselves
(Optimizer > Delete my data). Finalized drafts are copies of saved versions, so they expire sooner.

Usage:  python scripts/purge_stale_drafts.py [--db PATH] [--finalized-days 30] [--active-days 90] [--apply]
For Supabase use supabase/maintenance/purge_stale_drafts.sql (manual, reviewed).
"""
import argparse
import datetime
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


def purge(path, finalized_days=30, active_days=90, apply=False, now=None):
    now = now or datetime.datetime.now(datetime.timezone.utc)
    cut_final = (now - datetime.timedelta(days=finalized_days)).isoformat()
    cut_active = (now - datetime.timedelta(days=active_days)).isoformat()
    where = "(status='finalized' and updated_at < ?) or (status='active' and updated_at < ?)"
    db = sqlite3.connect(path)
    try:
        count = db.execute(f"select count(*) from resume_drafts where {where}", (cut_final, cut_active)).fetchone()[0]
        if apply and count:
            db.execute(f"delete from resume_drafts where {where}", (cut_final, cut_active))
            db.commit()
        return count
    finally:
        db.close()


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=os.getenv("OPTIMIZER_DB", ""))
    parser.add_argument("--finalized-days", type=int, default=30)
    parser.add_argument("--active-days", type=int, default=90)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    if not args.db or not os.path.isfile(args.db):
        print("Give --db or set OPTIMIZER_DB to an existing SQLite file")
        return 1
    count = purge(args.db, args.finalized_days, args.active_days, args.apply)
    print(f"{'Deleted' if args.apply else 'Would delete'} {count} stale draft(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
