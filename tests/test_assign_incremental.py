"""A run that catches up on weeks of filings meets new committees in bulk."""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "scraper"))

import resolve_donors  # noqa: E402


class _Cursor:
    """The daily assignment's own SQL on SQLite, minus its one Postgres cast."""

    def __init__(self, db):
        self.cur = db.cursor()

    def execute(self, sql, args=()):
        sql = sql.replace("extract(year from tran_date)::int", "substr(tran_date, 1, 4)")
        self.cur.execute(sql.replace("%s", "?"), args)

    def fetchall(self):
        return self.cur.fetchall()

    def fetchone(self):
        return self.cur.fetchone()


class _Connection:
    def __init__(self, db):
        self.db = db

    def cursor(self):
        return _Cursor(self.db)

    def commit(self):
        self.db.commit()


def test_a_new_committee_spelled_two_ways_does_not_fail_the_run(monkeypatch) -> None:
    db = sqlite3.connect(":memory:")
    db.executescript("""
        create table transactions (tran_date text, donor_id text, contributor_payee text,
            contributor_payee_committee_id text, addr_line1 text, zip text);
        create table donors (donor_id text primary key, display_name text,
            committee_id text, book_type text);
        create table donor_aliases (alias_key text primary key, donor_id text,
            raw_name text, norm_name text, addr_key text, source text);
        insert into transactions values
            ('2026-12-01', null, 'Friends of Pat Lee', '25999', '', ''),
            ('2026-12-02', null, 'Pat Lee, Friends of', '25999', '', ''),
            ('2026-12-02', null, 'Robin Park', '', '1 Main St', '97301');
    """)
    monkeypatch.setattr(resolve_donors.sb, "mark_donor_sum_years", lambda cur, years: list(years))
    resolve_donors.assign_incremental(_Connection(db))
    assert db.execute("select count(*) from donors where donor_id = 'c25999'").fetchone() == (1,)
    assert db.execute("select count(*) from transactions where donor_id is null").fetchone() == (0,)
