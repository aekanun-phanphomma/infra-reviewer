"""Show the report as one pull request comment, updated on every push.

The Action runs this in its own step, so linters never see the GitHub token.
"""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

BOT = "github-actions[bot]"
LIMIT = 60_000  # GitHub refuses comments over 65,536 characters
STATUS = {
    "0": "✅ **Passed**",
    "1": "❌ **Blocked**: fix the blocking findings and push again",
}
INCOMPLETE = "⚠️ **Review not completed**: this does not count as a pass"


def build_comment(report: str, exit_code: str, path: str, commit: str, run_url: str) -> str:
    if len(report) > LIMIT:
        report = report[:LIMIT].rsplit("\n", 1)[0] + "\n\nThe report was cut here. The full run has the rest.\n"
    return "\n\n".join([
        marker(path),
        STATUS.get(exit_code, INCOMPLETE),
        report or "No report was written. Open the full run to see why.",
        f"Commit {commit[:7]}, [full run]({run_url})",
    ])


def marker(path: str) -> str:
    return f"<!-- infra-reviewer {path} -->"


def _call(method: str, url: str, token: str, body: str | None = None):
    request = urllib.request.Request(
        url,
        method=method,
        data=None if body is None else json.dumps({"body": body}).encode(),
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def post_comment(api: str, repo: str, pull: str, token: str, path: str, body: str) -> None:
    comments = f"{api}/repos/{repo}/issues/{pull}/comments"
    page = 1
    while found := _call("GET", f"{comments}?per_page=100&page={page}", token):
        for comment in found:
            if comment["user"]["login"] == BOT and comment["body"].startswith(marker(path)):
                _call("PATCH", f"{api}/repos/{repo}/issues/comments/{comment['id']}", token, body)
                return
        page += 1
    _call("POST", comments, token, body)


def main() -> None:
    env = os.environ
    report = Path(env["REPORT"])
    body = build_comment(
        report.read_text(encoding="utf-8") if report.is_file() else "",
        env["EXIT_CODE"], env["REVIEW_PATH"], env["COMMIT"],
        f"{env['GITHUB_SERVER_URL']}/{env['GITHUB_REPOSITORY']}/actions/runs/{env['GITHUB_RUN_ID']}",
    )
    try:
        post_comment(env["GITHUB_API_URL"], env["GITHUB_REPOSITORY"], env["PULL_NUMBER"],
                     env["GITHUB_TOKEN"], env["REVIEW_PATH"], body)
    except urllib.error.HTTPError as error:
        hint = " Add 'pull-requests: write' to the job's permissions." if error.code == 403 else ""
        print(f"::warning::Could not comment on the pull request (HTTP {error.code}).{hint}")
    except OSError as error:
        print(f"::warning::Could not comment on the pull request: {error}")


if __name__ == "__main__":
    sys.exit(main())
