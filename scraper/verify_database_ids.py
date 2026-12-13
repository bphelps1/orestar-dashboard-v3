"""
verify_database_ids.py — check that Postgres and the pipeline's files hold the
same transactions.

Committee totals are built from the files in data/transactions. Explore and the
donor rankings read Postgres. process.py writes Postgres first and the workflow
publishes the files after it, so a run that dies in between leaves rows that
only Postgres has. The next run reads the last two weeks of filings again. That
misses a row filed earlier, and one that ORESTAR has since amended or deleted:
process.py deletes only the originals it finds in the files. Three runs failed
this way in October 2026, and the donor rankings counted a deleted $50,000 gift
for weeks while every committee total was right.

It compares transaction IDs, not amounts. Walking the primary key takes seconds;
reading the amounts would mean reading the whole table.

Usage:  python scraper/verify_database_ids.py
        (after pipeline_state.py pull transactions auxiliary)

Reads only, and exits 1 when the two differ. If another data workflow is
running, its files may not be published yet: wait for it and check again.
Otherwise look each ID up on ORESTAR.
  - Replaced or deleted there: remove the row with
    supabase_sync.delete_transactions(), which also marks its year for the
    donor rankings to be added up again.
  - Still there: run Daily Data Refresh with its filed date as refetch_from.
  - Only in the files: Supabase Full Load reloads the table from them.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import supabase_sync as s

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
PAGE_ROWS = 100_000
LISTED = 200  # rows named in the log


def file_rows(data_dir: Path) -> pd.DataFrame:
    """The ID of every transaction in the files, and of the original it amends."""
    shards = sorted((data_dir / "transactions").glob("txn_*.csv.gz"))
    if not shards:
        raise SystemExit("No transaction files here. First run: "
                         "python scripts/pipeline_state.py pull transactions auxiliary")
    return pd.concat([
        pd.read_csv(shard, usecols=["tran_id", "original id"], dtype=str)
        .apply(pd.to_numeric, errors="coerce")
        for shard in shards
    ], ignore_index=True)


def database_ids(cur) -> np.ndarray:
    """Every tran_id in Postgres, one page of the primary key at a time."""
    pages, last = [], 0
    while True:
        cur.execute("select tran_id from transactions where tran_id > %s "
                    "order by tran_id limit %s", (last, PAGE_ROWS))
        page = np.array([row[0] for row in cur.fetchall()], dtype=np.int64)
        pages.append(page)
        if len(page) < PAGE_ROWS:
            return np.concatenate(pages)
        last = int(page[-1])


def describe(cur, ids, rows: pd.DataFrame, data_dir: Path) -> list[str]:
    """One line for each database-only row, with what the files say became of it."""
    cur.execute("select tran_id, coalesce(original_id, tran_id), filed_date, amount, filer, filer_id "
                "from transactions where tran_id = any(%s) order by tran_id",
                ([int(i) for i in ids],))
    found = cur.fetchall()
    # Every version of a transaction names the first one, and each newer version
    # has a higher ID.
    versions = rows[rows["original id"].isin([row[1] for row in found])]
    newest = versions.groupby("original id")["tran_id"].max()
    log = data_dir / "orestar_deletions.json"
    deleted = {int(entry["original_id"]): entry["deletion_id"]
               for entry in (json.loads(log.read_text()) if log.exists() else [])
               if not entry["outranked_by_later_version"]}
    lines = []
    for tran_id, original, filed, amount, filer, filer_id in found:
        if original in deleted:
            fate = f"deleted on ORESTAR by {deleted[original]}"
        elif newest.get(original, 0) > tran_id:
            fate = f"replaced by {int(newest[original])}"
        else:
            fate = "nothing in the files replaces or deletes it"
        lines.append(f"{tran_id}  filed {filed}  ${amount or 0:,.2f}  {filer} ({filer_id}): {fate}")
    return lines


def main(data_dir: Path = DATA_DIR) -> int:
    rows = file_rows(data_dir)
    in_files = rows["tran_id"].dropna().astype(np.int64).unique()
    conn = s._connect()
    try:
        conn.set_session(readonly=True)
        cur = conn.cursor()
        in_database = database_ids(cur)
        only_database = np.setdiff1d(in_database, in_files)
        only_files = np.setdiff1d(in_files, in_database)
        print(f"Transactions in the database: {len(in_database):,}. In the files: {len(in_files):,}.")
        if not len(only_database) and not len(only_files):
            print("Both hold the same ones.")
            return 0
        if len(only_database):
            print(f"Only in the database: {len(only_database):,}")
            for line in describe(cur, only_database[:LISTED], rows, data_dir):
                print(f"  {line}")
        if len(only_files):
            print(f"Only in the files: {len(only_files):,}")
            for tran_id in only_files[:LISTED]:
                print(f"  {tran_id}")
        if max(len(only_database), len(only_files)) > LISTED:
            print(f"Each list stops after {LISTED}.")
    finally:
        conn.close()
    print(f"::error::Transactions only in the database: {len(only_database):,}. Only in the files: "
          f"{len(only_files):,}. Explore and the donor rankings do not match the committee totals. "
          "The top of scraper/verify_database_ids.py says what to do.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
