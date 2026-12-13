"""Loans on a page that covers several ORESTAR committee numbers.

ORESTAR states what it counted as cash for each number on its own, so each
number's loans are checked against that number's statement and no other.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent / "scraper"))

import generate_activity_snapshot  # noqa: E402
import process as P  # noqa: E402
from balance_snapshot import (  # noqa: E402
    CALCULATION_VERSION,
    EMPTY_CASH_SCOPE_DIGEST,
    cash_scope_digests,
)

LOAN = ("C", "Loan Received (Non-Exempt)")
EXEMPT_LOAN = ("OR", "Loan Received (Exempt)")
GIFT = ("C", "Cash Contribution")
READ_AT = 1_800_000_000.0


def _row(tran_id: str, number: str, month: str, amount: float, kind=LOAN) -> dict:
    return {
        "tran_id": tran_id,
        "filed_date": pd.Timestamp(f"{month}-15"),
        "amount": amount,
        "tran_type": kind[0],
        "sub_type": kind[1],
        "contributor_payee": "Counterparty",
        "filer": "Friends of Two Numbers",
        "filer id": number,
        "year": int(month[:4]),
        "month": month,
        "book_type": "Individual",
        "is_out_of_state": False,
        "_undated": False,
    }


def _statement(
    contributions: float = 0.0, *, loans: float = 0.0, exempt: float = 0.0,
    begin: float = 0.0,
) -> dict:
    """One number's statement for a year. ORESTAR's contributions line already
    includes the non-exempt loans it counted; exempt loans have their own."""
    return {
        "beginning_balance": begin,
        "contributions": contributions,
        "expenditures": 0.0,
        "other_receipts": 0.0,
        "other_disbursements": 0.0,
        "balance_adjustments": 0.0,
        "ending_cash_balance": round(begin + contributions + exempt, 2),
        "loans_received": loans,
        "loans_received_exempt": exempt,
        "loan_payments": 0.0,
        "loan_payments_exempt": 0.0,
        "summary_field_version": 2,
        "scrape_ts": READ_AT,
    }


def _page(
    tmp_path: Path, rows: list[dict], statements: dict[str, dict[str, dict]],
    *, unread: tuple[tuple[str, str], ...] = (),
) -> dict:
    """Aggregate one page. Every statement was read against exactly these rows,
    except those in ``unread``, which were left over from an earlier reading."""
    data_dir = tmp_path / "data"
    agg_dir = data_dir / "aggregated"
    transaction_dir = data_dir / "transactions"
    agg_dir.mkdir(parents=True)
    transaction_dir.mkdir()

    numbers = sorted(statements)
    scope_digest, year_digests = cash_scope_digests(rows)
    ending = {
        number: years[max(years)]["ending_cash_balance"]
        for number, years in statements.items()
    }
    for number, years in statements.items():
        for year, statement in years.items():
            if (number, year) not in unread:
                statement.update(
                    app_year_transaction_digest=year_digests.get(
                        year, EMPTY_CASH_SCOPE_DIGEST),
                    calculation_version=CALCULATION_VERSION,
                    scope_capture_id="|".join(numbers) + "@test",
                )
    (data_dir / "orestar_yearly_summaries.json").write_text(json.dumps({
        number: {
            "years": years,
            "ts": READ_AT,
            "comparison_capture": {
                "version": 2,
                "status": "paired",
                "captured_at": READ_AT,
                "orestar_year": int(max(years)),
                "orestar_ending_cash_balance": ending[number],
                "app_scope_key": "|".join(numbers),
                "app_scope_filer_ids": numbers,
                "app_cash_on_hand": round(sum(ending.values()), 2),
                "app_tran_count": len(rows),
                "app_transaction_snapshot_id": "sha256:at-capture",
                "app_scope_transaction_digest": scope_digest,
                "app_snapshot_created_at": "2027-01-01T00:00:00",
                "calculation_version": CALCULATION_VERSION,
                "scope_capture_id": "|".join(numbers) + "@test",
            },
        }
        for number, years in statements.items()
    }))

    df = pd.DataFrame(rows)
    of_type = {kind: df[df["tran_type"] == kind].copy()
               for kind in ("C", "E", "OR", "OD", "O")}
    with patch.object(P, "DATA_DIR", data_dir), \
         patch.object(P, "AGG_DIR", agg_dir), \
         patch.object(P, "TRANS_DIR", transaction_dir), \
         patch.object(P, "transaction_snapshot_id", return_value="sha256:now"), \
         patch.object(P, "_row_completeness", return_value={}), \
         patch.object(P, "_row_diff", return_value=({}, [])), \
         patch.object(P, "_certified_orestar_absent",
                      return_value=({}, set(), None)), \
         patch.object(P.supabase_sync, "bulk_upsert_filer_detail"), \
         patch.object(P.supabase_sync, "upsert_dashboard_cache"), \
         patch.object(P.supabase_sync, "get_dashboard_cache", return_value={}), \
         patch.object(generate_activity_snapshot, "generate", return_value={
             "meta": {"total_candidates": 0}, "legislative_map": {}}):
        P.aggregate_filers(
            df, of_type["C"], of_type["C"].iloc[0:0].copy(), of_type["E"],
            of_type["OR"], of_type["OD"], of_type["O"],
            "filer", "contributor_payee",
        )
    [detail] = (agg_dir / "filers").glob("*.json")
    return json.loads(detail.read_text())


def _cash_by_month(detail: dict) -> dict[str, float]:
    return {row["month"]: row["cash_balance_net"] for row in detail["timeline"]}


def test_a_closed_numbers_loans_are_checked_after_it_registers_again(
    tmp_path,
) -> None:
    """Friends of Lynn Peterson: 5744 stopped before 18404 started, so no year
    has a statement for both, and 5744's 2006 loans stayed in the balance."""
    detail = _page(
        tmp_path,
        [
            _row("old-loan", "5744", "2006-05", 75_161.18),
            _row("old-gift", "5744", "2006-06", 500.00, GIFT),
            _row("new-gift", "18404", "2017-03", 710.32, GIFT),
        ],
        {
            "5744": {"2006": _statement(500.00, loans=0.00)},
            "18404": {"2017": _statement(710.32)},
        },
    )

    assert detail["filer_ids"] == ["18404", "5744"]
    assert detail["cash_on_hand"] == 1_210.32
    assert _cash_by_month(detail) == {
        "2006-05": 0.00, "2006-06": 500.00, "2017-03": 710.32,
    }
    # The loan stays on the page; only the cash leaves it out, and says why.
    assert detail["timeline"][0]["loans_received"] == 75_161.18
    assert detail["nonexempt_loan_cash_treatment"] == {
        "2006": {"transaction_total": 75_161.18, "orestar_counted": 0.00},
    }
    # Nothing is left waiting for a reading, so the page is compared normally.
    comparison = detail["orestar_comparison"]
    assert comparison["annual_summary_refresh_years"] == []
    assert comparison["actionable"] is True


def test_each_number_follows_its_own_statement_in_a_year_they_share(
    tmp_path,
) -> None:
    detail = _page(
        tmp_path,
        [
            _row("a-jan", "10", "2010-01", 1.00),
            _row("a-feb", "10", "2010-02", 1.00),
            _row("a-mar", "10", "2010-03", 1.00),
            _row("b-feb", "20", "2010-02", 50.00),
            _row("c-apr", "30", "2010-04", 9.00),
        ],
        {
            "10": {"2010": _statement(1.00, loans=1.00)},
            "20": {"2010": _statement(50.00, loans=50.00)},
            "30": {"2010": _statement(0.00, loans=0.00)},
        },
    )

    assert detail["cash_on_hand"] == 51.00
    # 10's dollar is spread over 10's months only, 20's loan keeps its month in
    # full, and 30's, which ORESTAR does not count, drops out.
    assert _cash_by_month(detail) == {
        "2010-01": 0.34, "2010-02": 50.33, "2010-03": 0.33, "2010-04": 0.00,
    }
    assert detail["nonexempt_loan_cash_treatment"] == {
        "2010": {"transaction_total": 62.00, "orestar_counted": 51.00},
    }


def test_a_loan_we_do_not_hold_is_not_added_through_another_number(
    tmp_path,
) -> None:
    detail = _page(
        tmp_path,
        [_row("a-loan", "10", "2010-01", 100.00),
         _row("b-gift", "20", "2010-01", 5.00, GIFT)],
        {
            "10": {"2010": _statement(100.00, loans=100.00)},
            # ORESTAR counts a $40 loan here that none of our rows explains.
            "20": {"2010": _statement(45.00, loans=40.00)},
        },
    )

    # A missing row stays visible as a difference from ORESTAR's $145.00.
    assert detail["cash_on_hand"] == 105.00
    assert detail["nonexempt_loan_cash_treatment"] == {}


def test_only_the_number_without_a_current_statement_is_left_waiting(
    tmp_path,
) -> None:
    detail = _page(
        tmp_path,
        [
            _row("a-2006", "10", "2006-01", 100.00),
            _row("a-2010", "10", "2010-01", 30.00),
            _row("b-2010", "20", "2010-02", 70.00),
        ],
        {
            "10": {"2006": _statement(0.00, loans=0.00),
                   "2010": _statement(0.00, loans=0.00)},
            "20": {"2010": _statement(0.00, loans=0.00)},
        },
        unread=(("20", "2010"),),
    )

    # 20's loan cannot be checked, so its row stands and the page says so.
    assert detail["cash_on_hand"] == 70.00
    assert _cash_by_month(detail) == {
        "2006-01": 0.00, "2010-01": 0.00, "2010-02": 70.00,
    }
    comparison = detail["orestar_comparison"]
    assert comparison["annual_summary_refresh_years"] == ["2010"]
    assert comparison["actionable"] is False


def test_exempt_loans_are_dropped_only_for_the_number_that_reports_none(
    tmp_path,
) -> None:
    detail = _page(
        tmp_path,
        [
            _row("a-gift", "10", "2012-01", 5.00, GIFT),
            _row("a-exempt", "10", "2012-01", 400.00, EXEMPT_LOAN),
            _row("b-exempt", "20", "2012-02", 60.00, EXEMPT_LOAN),
            _row("a-later", "10", "2013-01", 300.00, EXEMPT_LOAN),
        ],
        {
            "10": {"2012": _statement(5.00, exempt=0.00),
                   "2013": _statement(begin=5.00, exempt=0.00)},
            "20": {"2012": _statement(exempt=60.00)},
        },
    )

    # 2013 has no statement for 20, which holds nothing that year.
    assert detail["cash_on_hand"] == 65.00
    assert detail["exempt_loans_excluded"] == {"2012": 400.00, "2013": 300.00}
    assert detail["orestar_comparison"]["annual_summary_refresh_years"] == []
