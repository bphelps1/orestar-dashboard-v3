"""scripts/install_playwright.sh must name a permanent failure as permanent.

On 2026-11-06 GitHub moved ubuntu-latest to 26.04, for which Playwright 1.58
has no Chromium build. The script retried three times and reported a CDN
outage, "re-run the workflow", for five weeks.
"""
import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parent.parent / "scripts" / "install_playwright.sh"

# Stands in for `python`: logs each call, then acts out one scenario.
FAKE_PYTHON = """#!/bin/bash
echo "$*" >> "$CALLS"
if [ "$1" = "-" ]; then exit "${SMOKE_EXIT:-0}"; fi
n=$(grep -c 'playwright install' "$CALLS")
case "$SCENARIO" in
  unsupported)
    echo "Failed to install browsers"
    echo "Error: ERROR: Playwright does not support chromium on ubuntu26.04-x64"
    exit 1 ;;
  cdn)
    echo "Error: Download failed: server returned code 403" >&2
    exit 1 ;;
  recovers)
    [ "$n" -ge 3 ] && exit 0
    echo "Error: Download failed: server returned code 403" >&2
    exit 1 ;;
  *) exit 0 ;;
esac
"""


def run(tmp_path, scenario, **env):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "python").write_text(FAKE_PYTHON)
    (bindir / "sleep").write_text("#!/bin/bash\nexit 0\n")
    # No real apt, sudo or timeout: the script must not touch this machine.
    for name in ("sudo", "apt-get"):
        (bindir / name).write_text("#!/bin/bash\nexit 0\n")
    for f in bindir.iterdir():
        f.chmod(0o755)
    calls = tmp_path / "calls"
    calls.touch()
    result = subprocess.run(
        ["bash", str(SCRIPT)], capture_output=True, text=True, timeout=60,
        env={"PATH": f"{bindir}:/usr/bin:/bin", "CALLS": str(calls),
             "SCENARIO": scenario, "TMPDIR": str(tmp_path), **env})
    installs = [l for l in calls.read_text().splitlines() if "playwright install" in l]
    return result, installs


def test_unsupported_os_fails_once_and_says_so(tmp_path):
    result, installs = run(tmp_path, "unsupported")
    assert result.returncode == 1
    assert installs == ["-m playwright install chromium"]
    error = [l for l in result.stdout.splitlines() if l.startswith("::error::")]
    assert len(error) == 1
    assert "does not support chromium on ubuntu26.04-x64" in error[0]
    assert "runs-on" in error[0]
    for wrong in ("upstream", "CDN", "outage"):
        assert wrong not in result.stdout


def test_download_failure_is_still_retried(tmp_path):
    result, installs = run(tmp_path, "cdn")
    assert result.returncode == 1
    assert len(installs) == 6          # three attempts, each with the apt fallback
    assert "after 3 attempts" in result.stdout
    assert "does not support" not in result.stdout


def test_transient_failure_recovers(tmp_path):
    result, installs = run(tmp_path, "recovers")
    assert result.returncode == 0, result.stdout
    assert "installed on attempt 2" in result.stdout


def test_browser_that_will_not_launch_gets_system_deps(tmp_path):
    result, installs = run(tmp_path, "ok", SMOKE_EXIT="1")
    assert result.returncode == 0
    assert installs[-1].endswith("--with-deps")


def test_success_path(tmp_path):
    result, installs = run(tmp_path, "ok")
    assert result.returncode == 0
    assert installs == ["-m playwright install chromium"]
