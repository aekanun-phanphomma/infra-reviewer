import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from infra_reviewer import comment
from infra_reviewer.models import Finding, Review
from infra_reviewer.report import to_markdown


@pytest.fixture
def github(monkeypatch, tmp_path):
    """A small fake of GitHub's comment API."""
    class Fake(HTTPServer):
        comments: list = []
        writes: list = []
        status = 200

    class Handler(BaseHTTPRequestHandler):
        def answer(self, data, status=200):
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())

        def do_GET(self):
            page = int(self.path.rsplit("=", 1)[1])
            self.answer(self.server.comments[(page - 1) * 100:page * 100])

        def write(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["body"]
            self.server.writes.append((self.command, self.path, body))
            self.answer({}, self.server.status)

        do_POST = do_PATCH = write

        def log_message(self, *args):
            pass

    server = Fake(("127.0.0.1", 0), Handler)
    server.comments, server.writes = [], []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    report = tmp_path / "review.md"
    report.write_text("# Infra review\n", encoding="utf-8")
    for name, value in {
        "REPORT": str(report), "EXIT_CODE": "1", "REVIEW_PATH": ".", "COMMIT": "abcdef123456",
        "PULL_NUMBER": "7", "GITHUB_TOKEN": "fake", "GITHUB_REPOSITORY": "me/repo",
        "GITHUB_RUN_ID": "9", "GITHUB_SERVER_URL": "https://github.com",
        "GITHUB_API_URL": f"http://127.0.0.1:{server.server_port}",
    }.items():
        monkeypatch.setenv(name, value)
    yield server
    server.shutdown()
    server.server_close()


def test_first_run_creates_a_comment(github):
    comment.main()
    [(method, path, body)] = github.writes
    assert (method, path) == ("POST", "/repos/me/repo/issues/7/comments")
    assert "**Blocked**" in body and "# Infra review" in body and "Commit abcdef1" in body


def test_next_run_updates_the_same_comment_even_on_a_later_page(github):
    mine = comment.marker(".")
    other = {"id": 1, "user": {"login": "someone"}, "body": mine}  # copied marker, not ours
    github.comments = [other] * 100 + [{"id": 42, "user": {"login": comment.BOT}, "body": mine + "\nold"}]
    comment.main()
    assert [w[:2] for w in github.writes] == [("PATCH", "/repos/me/repo/issues/comments/42")]


@pytest.mark.parametrize("code", ["2", ""])
def test_missing_report_is_never_shown_as_a_pass(github, monkeypatch, tmp_path, code):
    monkeypatch.setenv("REPORT", str(tmp_path / "none.md"))
    monkeypatch.setenv("EXIT_CODE", code)
    comment.main()
    assert "not completed" in github.writes[0][2] and "Passed" not in github.writes[0][2]


def test_missing_permission_warns_and_does_not_fail(github, capsys):
    github.status = 403
    comment.main()
    out = capsys.readouterr().out
    assert out.startswith("::warning::") and "pull-requests: write" in out


def test_long_report_fits_in_a_comment():
    body = comment.build_comment("- finding\n" * 10_000, "1", ".", "abc", "https://x")
    assert len(body) < 65_536 and "was cut here" in body


def test_reviewed_code_cannot_mention_people_or_add_links():
    finding = Finding(file="a`@team.tf", line=1, severity="high", source="ai",
                      problem="@team ![x](https://evil.example/p.png) <img src=x>", evidence="x", fix="")
    text = to_markdown(Review(findings=[finding]), [finding], [])
    assert "@team" not in text and "](" not in text and "<img" not in text and "a`" not in text
