"""One issue per outage, opened and closed by scripts/stale_data_alert.py.

A local server stands in for both the live database and GitHub, so these run
the script's real requests.
"""
import json
import re
import sys
import threading
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import stale_data_alert as alert  # noqa: E402

BOT = "github-actions[bot]"


class World:
    """What the script can see: the homepage's summary and GitHub's issues."""

    def __init__(self):
        self.summary = {"newest_filed_date": "2026-11-05", "date_range_end": "2026-11-04"}
        self.issues = []
        self.failed_reads = 0  # how many more reads of the summary will fail
        self.reads = 0

    def open(self):
        return [i["title"] for i in self.issues if i["state"] == "open"]

    def add(self, title, login, assignees=(), body=""):
        number = len(self.issues) + 1
        self.issues.append({
            "number": number, "title": title, "state": "open", "user": {"login": login},
            "assignees": list(assignees), "body": body, "comments": [],
            "html_url": f"https://github.com/o/r/issues/{number}",
        })
        return self.issues[-1]

    def reply(self, method, url, headers, body):
        """(status, JSON) for one request, as Supabase or GitHub would answer."""
        path, query = url.path, parse_qs(url.query)
        if path == "/rest/v1/dashboard_cache":
            assert headers["apikey"].startswith("sb_publishable_")
            assert query == {"key": ["eq.summary"], "select": ["data"]}
            self.reads += 1
            if self.failed_reads:
                self.failed_reads -= 1
                return 503, {}
            return 200, [{"data": self.summary}]
        assert headers["Authorization"] == "Bearer token"
        if (method, path) == ("GET", "/repos/o/r/issues"):
            assert query["state"] == ["open"]
            return 200, [i for i in self.issues
                         if i["state"] == "open" and i["user"]["login"] == query["creator"][0]]
        if (method, path) == ("POST", "/repos/o/r/issues"):
            return 201, self.add(login=BOT, **body)
        number, comments = re.fullmatch(r"/repos/o/r/issues/(\d+)(/comments)?", path).groups()
        issue = self.issues[int(number) - 1]
        if comments:
            assert method == "POST"
            issue["comments"].append(body["body"])
            return 201, {}
        assert method == "PATCH"
        issue.update(body)
        return 200, issue


@pytest.fixture
def world(tmp_path, monkeypatch):
    world = World()

    class Handler(BaseHTTPRequestHandler):
        def answer(self):
            size = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(size)) if size else None
            status, data = world.reply(self.command, urlsplit(self.path), self.headers, body)
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())

        do_GET = do_POST = do_PATCH = answer

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    here = f"http://127.0.0.1:{server.server_port}"

    # The site's real settings file, pointed at the local server.
    config, swapped = re.subn(r"https://\w+\.supabase\.co", here, alert.SITE_CONFIG.read_text())
    assert swapped == 1
    (tmp_path / "supabase.js").write_text(config)
    monkeypatch.setattr(alert, "SITE_CONFIG", tmp_path / "supabase.js")
    monkeypatch.setattr(alert.time, "sleep", lambda seconds: None)
    for name, value in {
        "GITHUB_API_URL": here, "GITHUB_SERVER_URL": "https://github.com", "GITHUB_TOKEN": "token",
        "GITHUB_REPOSITORY": "o/r", "GITHUB_REPOSITORY_OWNER": "owner", "TEST_ALERT": "",
    }.items():
        monkeypatch.setenv(name, value)

    def run(when: str, test: bool = False):
        """Run the script at a moment in UTC."""
        moment = datetime.fromisoformat(when).replace(tzinfo=timezone.utc)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return moment.astimezone(tz)

        monkeypatch.setattr(alert, "datetime", Clock)
        monkeypatch.setenv("TEST_ALERT", "true" if test else "false")
        alert.main()

    world.run = run
    yield world
    server.shutdown()
    server.server_close()


def test_the_autumn_outage_opens_one_issue_and_the_catch_up_closes_it(world):
    opened_on = {}
    day = date(2026, 11, 6)
    while day < date(2026, 12, 12):  # every refresh failed, and the check ran after each
        world.run(f"{day}T20:00")
        opened_on.setdefault(len(world.issues), day)
        day += timedelta(days=1)

    assert opened_on == {0: date(2026, 11, 6), 1: date(2026, 11, 9)}
    issue = world.issues[0]
    assert (issue["title"], issue["state"]) == (alert.TITLE, "open")
    assert issue["assignees"] == ["owner"]
    assert issue["body"].startswith(
        "The newest filing on the dashboard is from November 5, 2026, 4 days before this issue was opened.")
    assert "https://github.com/o/r/actions/workflows/daily-refresh.yml" in issue["body"]

    world.summary["newest_filed_date"] = "2026-12-11"
    world.run("2026-12-12T20:00")
    assert issue["state"] == "closed"
    assert issue["comments"] == ["The newest filing on the dashboard is now from December 11, 2026."]

    world.run("2026-12-20T20:00")  # a later outage is a new issue
    assert [i["state"] for i in world.issues] == ["closed", "open"]


def test_a_partial_catch_up_leaves_the_issue_open(world):
    world.run("2026-12-12T20:00")
    world.summary["newest_filed_date"] = "2026-12-02"
    world.run("2026-12-12T23:00")
    assert world.open() == [alert.TITLE]
    assert len(world.issues) == 1 and world.issues[0]["comments"] == []


def test_days_are_counted_in_oregon_like_the_homepage(world):
    world.run("2026-11-09T07:30")  # still November 8 in Oregon
    assert world.open() == []
    world.run("2026-11-09T08:30")
    assert world.open() == [alert.TITLE]


def test_a_summary_without_the_filed_date_is_judged_like_the_homepage(world):
    world.summary = {"date_range_end": "2026-11-05"}
    world.run("2026-11-08T20:00")
    assert world.open() == []
    world.run("2026-11-09T20:00")
    assert world.open() == [alert.TITLE]


def test_a_test_alert_is_labelled_and_the_next_run_closes_it(world):
    world.run("2026-11-06T20:00", test=True)
    assert world.open() == [alert.TEST_TITLE]
    assert world.issues[0]["assignees"] == ["owner"]
    assert world.issues[0]["body"].startswith("This is a test,")
    world.run("2026-11-07T20:00")
    assert world.open() == []


def test_a_test_alert_never_stands_in_for_a_real_one(world):
    world.run("2026-11-08T20:00", test=True)
    # By the next run the data is behind, so even a run asked to test reports it.
    world.run("2026-11-09T20:00", test=True)
    assert world.open() == [alert.TEST_TITLE, alert.TITLE]
    world.run("2026-11-10T20:00")
    assert len(world.issues) == 2


def test_someone_elses_issue_is_neither_counted_nor_closed(world):
    world.add(alert.TITLE, "a-visitor")
    world.run("2026-11-06T20:00")
    assert world.open() == [alert.TITLE]
    world.run("2026-11-09T20:00")
    assert [i["user"]["login"] for i in world.issues] == ["a-visitor", BOT]


def test_a_slow_database_is_asked_again(world):
    world.failed_reads = 2
    world.run("2026-11-09T20:00")
    assert world.open() == [alert.TITLE]


def test_an_unreadable_date_fails_the_run_and_changes_nothing(world):
    world.run("2026-11-09T20:00")
    world.failed_reads, world.reads = 99, 0
    with pytest.raises(OSError):
        world.run("2026-11-10T20:00")
    assert world.reads == 3
    assert world.open() == [alert.TITLE] and world.issues[0]["comments"] == []


def test_the_workflow_runs_after_every_daily_refresh():
    def load(name):
        return yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text())

    workflow = load("stale-data-alert.yml")
    # YAML reads the bare key `on` as True. A renamed refresh would stop the
    # alert without any error.
    assert workflow[True]["workflow_run"] == {
        "workflows": [load("daily-refresh.yml")["name"]], "types": ["completed"]}
    assert workflow["permissions"] == {"contents": "read", "issues": "write"}
    step = workflow["jobs"]["check"]["steps"][-1]
    assert step["run"] == "python3 scripts/stale_data_alert.py"
    assert step["env"] == {"GITHUB_TOKEN": "${{ github.token }}", "TEST_ALERT": "${{ inputs.test }}"}
