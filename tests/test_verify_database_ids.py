"""The database and the pipeline's files must hold the same transactions.

Three daily refreshes in October 2026 wrote their rows to Postgres and then
failed before publishing the files. Nothing compared the two, so the donor
rankings went on counting amended and deleted transactions until December.
"""
import gzip
import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scraper"))

import verify_database_ids as check  # noqa: E402


class Database:
    """The transactions table, answering the script's two queries."""

    def __init__(self):
        self.rows = {}
        self.page_sizes = []
        self.read_only = self.closed = False

    def add(self, tran_id, original=None, amount=10, filer="Friends of Somebody"):
        self.rows[tran_id] = (tran_id, original or tran_id, "2026-10-07", amount, filer, "123")

    def cursor(self):
        return self

    def set_session(self, readonly):
        self.read_only = readonly

    def close(self):
        self.closed = True

    def execute(self, sql, params):
        assert self.read_only and sql.startswith("select ")
        if "limit" in sql:
            after, size = params
            self.answer = [(i,) for i in sorted(self.rows) if i > after][:size]
            self.page_sizes.append(len(self.answer))
        else:
            self.answer = [self.rows[i] for i in sorted(params[0])]

    def fetchall(self):
        return self.answer


@pytest.fixture
def world(tmp_path, monkeypatch, capsys):
    """Run the check on a database and on files given as {tran_id: original id}."""
    database = Database()
    monkeypatch.setattr(check.s, "_connect", lambda: database)

    def run(files, deletions=()):
        (tmp_path / "transactions").mkdir(exist_ok=True)
        for year, ids in files.items():
            with gzip.open(tmp_path / "transactions" / f"txn_{year}.csv.gz", "wt") as out:
                out.write("tran_id,filer,original id\n")
                out.writelines(f"{i},Somebody,{original}\n" for i, original in ids.items())
        (tmp_path / "orestar_deletions.json").write_text(json.dumps([
            {"original_id": str(original), "deletion_id": str(deletion),
             "outranked_by_later_version": outranked}
            for original, deletion, outranked in deletions]))
        code = check.main(tmp_path)
        assert database.closed
        return code, capsys.readouterr().out

    run.database = database
    return run


def test_matching_sides_pass(world):
    for tran_id in (1, 2, 3):
        world.database.add(tran_id)
    code, out = world({2025: {1: 1, 2: 2}, 2026: {3: 3}})
    assert code == 0
    assert out == "Transactions in the database: 3. In the files: 3.\nBoth hold the same ones.\n"


def test_what_october_left_behind_is_found_and_explained(world):
    world.database.add(5862697, amount=200_000, filer="Bring Balance to Salem PAC")
    world.database.add(5869748, original=5862697, amount=200_000)
    world.database.add(5908765, amount=50_000, filer="Committee to Elect Lucetta Elmer")
    world.database.add(5861937, amount=27, filer="YES FOR INDY")
    code, out = world({2026: {5869748: 5862697}}, deletions=[(5908765, 5909291, False)])
    assert code == 1
    assert out.splitlines()[1:] == [
        "Only in the database: 3",
        "  5861937  filed 2026-10-07  $27.00  YES FOR INDY (123): "
        "nothing in the files replaces or deletes it",
        "  5862697  filed 2026-10-07  $200,000.00  Bring Balance to Salem PAC (123): "
        "replaced by 5869748",
        "  5908765  filed 2026-10-07  $50,000.00  Committee to Elect Lucetta Elmer (123): "
        "deleted on ORESTAR by 5909291",
        "::error::Transactions only in the database: 3. Only in the files: 0. Explore and the donor "
        "rankings do not match the committee totals. The top of scraper/verify_database_ids.py "
        "says what to do.",
    ]


def test_an_old_amendment_is_explained_by_the_newer_one(world):
    world.database.add(20, original=10)
    world.database.add(30, original=10)
    _, out = world({2026: {30: 10}})
    assert "  20  " in out and "replaced by 30" in out


def test_a_version_newer_than_the_files_is_never_called_replaced(world):
    # The files are the side that is behind here: deleting 20 would lose it.
    world.database.add(20, original=10)
    _, out = world({2026: {10: 10}})
    assert "nothing in the files replaces or deletes it" in out
    assert "Only in the files: 1\n  10\n" in out


def test_a_deletion_that_a_later_amendment_outranks_is_no_explanation(world):
    world.database.add(10)
    world.database.add(1)
    _, out = world({2026: {1: 1}}, deletions=[(10, 15, True)])
    assert "deleted on ORESTAR" not in out


def test_a_row_missing_from_the_database_is_found_too(world):
    world.database.add(1)
    code, out = world({2025: {1: 1}, 2026: {2: 2}})
    assert code == 1
    assert "Only in the files: 1\n  2\n" in out


def test_the_table_is_read_in_small_pages(world, monkeypatch):
    monkeypatch.setattr(check, "PAGE_ROWS", 2)
    for tran_id in (1, 2, 3, 4):  # the last page is exactly full
        world.database.add(tran_id)
    code, _ = world({2026: {1: 1, 2: 2, 3: 3, 4: 4}})
    assert code == 0
    assert world.database.page_sizes == [2, 2, 0]


def test_a_long_list_is_cut_but_counted_in_full(world, monkeypatch):
    monkeypatch.setattr(check, "LISTED", 2)
    for tran_id in (1, 2, 3, 4):
        world.database.add(tran_id)
    _, out = world({2026: {4: 4}})
    assert "Only in the database: 3\n" in out and "Each list stops after 2." in out
    assert "  2  filed" in out and "  3  filed" not in out


def test_missing_files_are_not_reported_as_a_difference(tmp_path, monkeypatch):
    monkeypatch.setattr(check.s, "_connect", lambda: pytest.fail("asked the database"))
    with pytest.raises(SystemExit, match="pipeline_state.py pull transactions auxiliary"):
        check.main(tmp_path)


def steps(workflow):
    data = yaml.safe_load((ROOT / ".github" / "workflows" / workflow).read_text())
    (job,) = data["jobs"].values()
    return job["steps"]


def position(steps, command):
    (found,) = [i for i, step in enumerate(steps) if command in (step.get("run") or "")]
    return found


def test_every_refresh_checks_what_it_has_just_published():
    refresh = steps("daily-refresh.yml")
    publish = position(refresh, "pipeline_state.py push transactions auxiliary")
    rekey = position(refresh, "scraper/refresh_donor_aggregates.py")
    here = position(refresh, "scraper/verify_database_ids.py")
    assert publish < rekey < here
    # A failed re-key must not skip it, and without a publication there is
    # nothing to compare with.
    assert refresh[publish]["id"] == "publish"
    assert refresh[here]["if"] == "${{ !cancelled() && steps.publish.outcome == 'success' }}"
    # It has to be able to fail the run, which is how anyone hears of it.
    assert "continue-on-error" not in refresh[here]


def test_the_check_can_be_run_on_request():
    on_request = steps("pipeline-state-check.yml")
    pull = position(on_request, "pipeline_state.py pull")
    assert {"transactions", "auxiliary"} <= set(on_request[pull]["run"].split())
    assert pull < position(on_request, "scraper/verify_database_ids.py")
