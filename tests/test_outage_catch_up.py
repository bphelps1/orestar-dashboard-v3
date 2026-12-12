"""Surviving an outage: what the daily fetch re-reads, and what it may call done.

Every scraper failed from 2026-11-06 to 2026-12-12, when GitHub moved
ubuntu-latest to an image the pinned Playwright has no browser for. The daily
fetch only ever looked back 14 days, so restoring it would still have lost the
filings of 2026-11-05..27. No browser or database is used here.
"""

from __future__ import annotations

import contextlib
import re
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "scraper"))

import fetch as F  # noqa: E402

LAST_GOOD = date(2026, 11, 5)
BACK = date(2026, 12, 12)


class _Closable:
    def close(self) -> None:
        pass


@pytest.fixture
def daily(tmp_path, monkeypatch):
    """Run the daily fetch on a given day; returns the windows it requested."""
    monkeypatch.setattr(F, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(F, "FETCHED_LOG", tmp_path / "fetched_windows.json")
    monkeypatch.setattr(F, "sync_playwright", lambda: contextlib.nullcontext(object()))
    monkeypatch.setattr(F, "setup_browser", lambda p: (_Closable(), None, None))
    monkeypatch.setattr(F, "_flush_record_counts", lambda: None)
    monkeypatch.delenv("ORESTAR_SEARCH_BUDGET_PATH", raising=False)
    path = tmp_path / "export.xlsx"
    path.write_text("x")

    def run(today: date, *, rows=lambda t, s, e: 10, fails=lambda t, s, e: False,
            go=F.run_incremental, amounts=False):
        calls: list[tuple] = []
        size = {}

        def download_week(page, context, start, end, tran_type, raw_dir, date_field,
                          amt_from=None, amt_to=None, payee_prefix=None):
            calls.append((tran_type, start, end))
            window = (tran_type, start, end)
            if amounts:
                band = None if amt_from is None and amt_to is None else (amt_from, amt_to)
                window = (*window, band)
            size["rows"] = min(rows(*window), F.ORESTAR_ROW_CAP)
            return None if fails(*window) else path

        monkeypatch.setattr(F, "oregon_today", lambda: today)
        monkeypatch.setattr(F, "download_week", download_week)
        monkeypatch.setattr(F, "_validate_download", lambda p: size["rows"])
        go()
        return calls

    for n in range(30, -1, -1):
        run(LAST_GOOD - timedelta(days=n))
    return run


def _days(calls, tran_type="C"):
    return {s + timedelta(days=n) for t, s, e in calls if t == tran_type
            for n in range((e - s).days + 1)}


def test_a_healthy_day_looks_back_fourteen_days(daily) -> None:
    calls = daily(LAST_GOOD + timedelta(days=1))
    assert min(start for _, start, _ in calls) >= LAST_GOOD - timedelta(days=13)


def test_the_first_run_after_an_outage_covers_all_of_it(daily) -> None:
    missed = {LAST_GOOD + timedelta(days=n) for n in range((BACK - LAST_GOOD).days + 1)}
    calls = daily(BACK)
    for tran_type in F.TRAN_TYPES:
        assert missed <= _days(calls, tran_type)
    # One pass is enough: the next day is back to the ordinary fortnight.
    assert min(_days(daily(BACK + timedelta(days=1)))) >= BACK - timedelta(days=13)


def test_a_catch_up_cut_short_resumes_where_it_stopped(daily) -> None:
    stuck = (date(2026, 11, 12), date(2026, 11, 18))
    daily(BACK, fails=lambda t, s, e: t == "OD" and (s, e) == stuck)
    calls = daily(BACK + timedelta(days=1))
    assert ("OD", *stuck) in calls
    # Windows the first pass finished are not read again.
    assert ("C", *stuck) not in calls


def test_a_day_still_under_way_is_read_but_not_called_done(daily) -> None:
    assert BACK in _days(daily(BACK))
    logged = F._load_fetched(F.FETCHED_LOG)
    assert not any(date.fromisoformat(key[2]) >= BACK for key in logged)
    # Running twice in one day reads that day again.
    assert BACK in _days(daily(BACK))


def test_a_busy_day_read_part_way_is_read_again_once_over(daily) -> None:
    """2026-09-29: logged mid-day, then skipped when its week split to days."""
    busy = LAST_GOOD + timedelta(days=1)

    def rows(tran_type, start, end):
        return 4_900 * (tran_type == "C" and start <= busy <= end) + 60 * (end - start).days

    daily(busy, rows=rows)
    calls = daily(busy + timedelta(days=1), rows=rows)
    assert ("C", busy, busy) in calls


def test_an_outage_closes_over_several_runs_at_25_searches_each(daily) -> None:
    """ORESTAR blocks a runner after 25 searches; the gap needs about 40."""
    def rows(tran_type, start, end):
        over = {date(2026, 11, 5): 5_193, date(2026, 11, 26): 5_056}
        return over.get(start, 900) if tran_type == "C" and (end - start).days == 6 else 900

    read: set = set()
    for n in range(4):
        used = []

        def blocked(tran_type, start, end):
            used.append(1)
            if len(used) > 25:
                raise F.SessionExpiredError("redirected to the home page")

        calls = daily(BACK + timedelta(days=n), rows=rows, fails=blocked)
        read |= {(t, d) for t in F.TRAN_TYPES for d in _days(calls[:25], t)}
        if n == 0:
            assert len(calls) == 28       # 25 answered, three refused, then stop
    missed = {LAST_GOOD + timedelta(days=n) for n in range((BACK - LAST_GOOD).days + 1)}
    assert {(t, d) for t in F.TRAN_TYPES for d in missed} <= read
    assert F._first_uncovered_day(F._load_fetched(F.FETCHED_LOG), LAST_GOOD, BACK) is None


def test_a_block_the_form_does_not_survive_keeps_what_was_read(daily, monkeypatch) -> None:
    blocked = []

    def setup_browser(p):
        if blocked:
            raise RuntimeError("ORESTAR search form did not load.")
        return _Closable(), None, None

    def fails(tran_type, start, end):
        if tran_type == "OA" and start == LAST_GOOD + timedelta(days=7):
            blocked.append(1)
            raise F.SessionExpiredError("redirected to the home page")

    monkeypatch.setattr(F, "setup_browser", setup_browser)
    monkeypatch.setattr(F.time, "sleep", lambda seconds: None)
    daily(BACK, fails=fails)              # must not raise: process.py runs next
    logged = F._load_fetched(F.FETCHED_LOG)
    assert ("O", "2026-11-12", "2026-11-18") in logged
    assert ("OA", "2026-11-12", "2026-11-18") not in logged


def test_one_slow_first_page_load_does_not_cost_the_run(daily, monkeypatch) -> None:
    """2026-09-27 died on its first page load, before any search."""
    opens = []

    def setup_browser(p):
        opens.append(1)
        if len(opens) == 1:
            raise RuntimeError("ORESTAR search form did not load.")
        return _Closable(), None, None

    monkeypatch.setattr(F, "setup_browser", setup_browser)
    monkeypatch.setattr(F.time, "sleep", lambda seconds: None)
    assert LAST_GOOD + timedelta(days=1) in _days(daily(BACK))


def test_a_capped_day_is_done_only_once_its_parts_are(daily) -> None:
    busy = LAST_GOOD + timedelta(days=1)
    key = ("C", str(busy), str(busy))
    parts = len(F.AMOUNT_BANDS)

    def rows(tran_type, start, end, amount=None):
        return 6_000 if tran_type == "C" and start <= busy <= end and amount is None else 50

    def run(stop_after):
        seen = []

        def fails(tran_type, start, end, amount=None):
            seen.append(amount)
            if sum(a is not None for a in seen) > stop_after:
                raise F.SessionExpiredError("redirected to the home page")

        return daily(busy + timedelta(days=1), rows=rows, fails=fails, amounts=True)

    run(stop_after=4)
    assert key not in F._load_fetched(F.FETCHED_LOG)
    run(stop_after=parts)                 # reads the other seven
    assert sum(len(k) == 6 for k in F._load_fetched(F.FETCHED_LOG)) == parts
    run(stop_after=parts)
    assert key in F._load_fetched(F.FETCHED_LOG)
    # Entries narrowed by amount used to crash the daily check for split gaps.
    assert F.check_split_gaps() == 0


def test_one_type_missing_is_a_gap() -> None:
    fetched = {(t, "2026-10-01", "2026-11-05") for t in F.TRAN_TYPES}
    span = date(2026, 10, 1), LAST_GOOD
    assert F._first_uncovered_day(fetched, *span) is None
    assert F._first_uncovered_day(fetched - {("OA", "2026-10-01", "2026-11-05")},
                                  *span) == date(2026, 10, 1)
    assert F._first_uncovered_day({("ALL", "2026-10-01", "2026-11-05")}, *span) is None
    # Part of a day is not the day.
    narrowed = ("C", "2026-12-01", "2026-12-01", "None", "9.99", "None")
    rest = {(t, "2026-11-06", "2026-12-01") for t in F.TRAN_TYPES if t != "C"}
    assert F._first_uncovered_day(rest | {("C", "2026-11-06", "2026-11-30"), narrowed},
                                  date(2026, 11, 6), date(2026, 12, 1)) == date(2026, 12, 1)


def test_a_day_the_old_code_logged_unfinished_is_still_a_gap() -> None:
    """2026-11-05 was logged at 13:25 that day, with 79 of its 473 contributions."""
    fetched = {(t, "2026-10-01", "2026-11-04") for t in F.TRAN_TYPES}
    fetched |= {(t, "2026-11-05", "2026-11-05") for t in F.TRAN_TYPES}
    assert F._first_uncovered_day(fetched, date(2026, 10, 1), LAST_GOOD) == LAST_GOOD
    # Since then only finished days are logged, so a day on its own counts.
    fetched |= {(t, "2026-11-05", "2026-11-30") for t in F.TRAN_TYPES}
    fetched |= {(t, "2026-12-01", "2026-12-01") for t in F.TRAN_TYPES}
    assert F._first_uncovered_day(fetched, date(2026, 10, 1), date(2026, 12, 1)) is None


def test_a_refetch_ignores_the_log_and_never_passes_half_done(daily) -> None:
    before = F._load_fetched(F.FETCHED_LOG)
    week = date(2026, 10, 20), date(2026, 10, 26)
    assert ("C", "2026-10-20", "2026-10-26") in before
    calls = daily(BACK, go=lambda: F.run_refetch(*week))
    assert calls == [(t, *week) for t in F.TRAN_TYPES]
    assert F._load_fetched(F.FETCHED_LOG) == before
    with pytest.raises(SystemExit, match="1 windows were left unread"):
        daily(BACK, go=lambda: F.run_refetch(*week), fails=lambda t, s, e: t == "E")


def test_a_filed_date_backfill_can_still_finish(daily, capsys) -> None:
    daily(BACK, go=lambda: F.run_backfill(2026, 2026))
    assert F.count_remaining(2026, 2026) == 0
    capsys.readouterr()


def test_every_job_that_installs_a_browser_names_its_image() -> None:
    jobs = 0
    for path in (ROOT / ".github/workflows").glob("*.yml"):
        for job in re.split(r"(?m)^(?=  [\w-]+:\s*$)", path.read_text()):
            if "install_playwright.sh" in job:
                jobs += 1
                assert re.search(r"runs-on: ubuntu-\d\d\.\d\d$", job, re.M), path.name
    assert jobs
