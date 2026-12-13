"""Open a GitHub issue when the filings fall behind, and close it when they catch up.

Run by .github/workflows/stale-data-alert.yml after every Daily Data Refresh.
GitHub already sends a notice for each failed run, but an outage buries them:
86 runs failed between 2026-11-06 and 2026-12-12. This is one issue per outage,
assigned to the repository's owner.

It goes by the date on the homepage, not by whether the refresh passed, because
a refresh that ORESTAR cuts off can still end green. It reads that date as a
visitor does, with the site's public key: a broken pipeline secret stops the
refresh, and must not stop the alert too.
"""

import json
import os
import re
import time
import urllib.request
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

SITE_CONFIG = Path(__file__).resolve().parent.parent / "docs" / "lib" / "supabase.js"

# The homepage's own limit (docs/app.js). tests/freshness_frontend.test.cjs
# fails if the two ever differ.
STALE_AFTER_DAYS = 3
TITLE = "New filings have stopped reaching the dashboard"
TEST_TITLE = f"Test: {TITLE}"
RETRY_WAITS = (30, 120)  # seconds


def call(url: str, headers: dict, body: dict | None = None, method: str | None = None):
    data = json.dumps(body).encode() if body else None
    request = urllib.request.Request(url, data, headers, method=method)
    with urllib.request.urlopen(request, timeout=60) as reply:
        return json.load(reply)


def newest_filing() -> date:
    """The filing date the homepage shows."""
    config = SITE_CONFIG.read_text()
    site = re.search(r'__SUPABASE_URL\s*\|\| "(.+?)"', config)[1]
    key = re.search(r'__SUPABASE_ANON\s*\|\| "(.+?)"', config)[1]
    url = f"{site}/rest/v1/dashboard_cache?key=eq.summary&select=data"
    # The refresh that just finished can leave the database slow to answer.
    for wait in (*RETRY_WAITS, None):
        try:
            summary = call(url, {"apikey": key})[0]["data"]
            break
        except OSError as error:
            if wait is None:
                raise
            print(f"Could not read the summary ({error}); trying again in {wait}s.")
            time.sleep(wait)
    return date.fromisoformat(summary.get("newest_filed_date") or summary["date_range_end"])


def main() -> None:
    env = os.environ
    issues = f"{env['GITHUB_API_URL']}/repos/{env['GITHUB_REPOSITORY']}/issues"
    github = {"Authorization": f"Bearer {env['GITHUB_TOKEN']}"}

    filed = newest_filing()
    filed_on = f"{filed:%B} {filed.day}, {filed.year}"
    behind = (datetime.now(ZoneInfo("America/Los_Angeles")).date() - filed).days
    print(f"Newest filing: {filed_on} ({behind} days behind).")

    # Only the workflow's own: anyone can open an issue with the same title.
    open_alerts = [
        issue for issue in
        call(f"{issues}?state=open&creator=github-actions%5Bbot%5D&per_page=100", github)
        if issue["title"] in (TITLE, TEST_TITLE)
    ]

    if behind > STALE_AFTER_DAYS:
        title = TITLE
        reason = (f"The newest filing on the dashboard is from {filed_on}, {behind} days before "
                  "this issue was opened. The homepage is telling visitors that the data is behind.")
    elif env.get("TEST_ALERT") == "true":
        title = TEST_TITLE
        reason = "This is a test, to show that the alert reaches you. Nothing is wrong."
    else:
        for issue in open_alerts:
            call(f"{issues}/{issue['number']}/comments", github,
                 {"body": f"The newest filing on the dashboard is now from {filed_on}."})
            call(f"{issues}/{issue['number']}", github, {"state": "closed"}, "PATCH")
            print(f"Closed {issue['html_url']}")
        return

    # By title, so that a test still open cannot pass for the real alert.
    for issue in open_alerts:
        if issue["title"] == title:
            print(f"Already open: {issue['html_url']}")
            return
    runs = f"{env['GITHUB_SERVER_URL']}/{env['GITHUB_REPOSITORY']}/actions/workflows/daily-refresh.yml"
    opened = call(issues, github, {
        "title": title,
        "assignees": [env["GITHUB_REPOSITORY_OWNER"]],
        "body": f"{reason}\n\nThe daily refreshes and their logs: {runs}\n\n"
                "This issue closes itself once a refresh leaves the data up to date.",
    })
    print(f"Opened {opened['html_url']}")


if __name__ == "__main__":
    main()
