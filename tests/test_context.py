import json
import subprocess

import pytest

from infra_reviewer import ai, cli
from infra_reviewer.context import build_context, changed_ranges, related_files
from infra_reviewer.models import Review
from infra_reviewer.providers import Answer, Model


def git(root, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   cwd=root, check=True, capture_output=True)


def commit(root):
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "x")


def start_change(root):
    """Commit what is written so far to `main`, then work on branch `change`."""
    commit(root)
    git(root, "checkout", "-q", "-b", "change")


@pytest.fixture
def repo(tmp_path):
    """A git repo on `main`. Files written before start_change() are the base."""
    git(tmp_path, "init", "-b", "main")
    (tmp_path / ".keep").write_text("")
    return tmp_path


def big_file(repo, name="main.tf", lines=500):
    path = repo / name
    path.write_text("".join(f'x{n} = "{n}"\n' for n in range(1, lines + 1)))
    return path


def change_line(path, n, text):
    lines = path.read_text().splitlines()
    lines[n - 1] = text
    path.write_text("\n".join(lines) + "\n")


def test_changed_hunks_keep_real_line_numbers(repo):
    path = big_file(repo)
    start_change(repo)
    change_line(path, 250, 'x250 = "changed"')
    commit(repo)
    assert changed_ranges(repo, path, "main") == [(250, 250)]
    context = build_context(repo, path, "terraform", path.read_text(), "main", around=2)
    assert context.text == '...\n248: x248 = "248"\n249: x249 = "249"\n250: x250 = "changed"\n' \
        '251: x251 = "251"\n252: x252 = "252"\n...'
    assert context.shown == {248, 249, 250, 251, 252}


def test_separate_changes_are_shown_as_separate_regions(repo):
    path = big_file(repo)
    start_change(repo)
    change_line(path, 10, "a = 1")
    change_line(path, 400, "b = 2")
    commit(repo)
    text = build_context(repo, path, "terraform", path.read_text(), "main", around=1).text
    assert text.splitlines() == ['...', '9: x9 = "9"', "10: a = 1", '11: x11 = "11"', "...",
                                 '399: x399 = "399"', "400: b = 2", '401: x401 = "401"', "..."]


def test_a_removed_line_marks_the_line_before_it(repo):
    path = big_file(repo)
    start_change(repo)
    lines = path.read_text().splitlines()
    path.write_text("\n".join(lines[:99] + lines[100:]) + "\n")
    commit(repo)
    assert changed_ranges(repo, path, "main") == [(99, 99)]


def test_new_and_small_files_are_sent_whole(repo):
    small = big_file(repo, "small.tf", lines=50)
    start_change(repo)
    new = repo / "new.tf"
    new.write_text("".join(f"n{n} = {n}\n" for n in range(1, 301)))
    change_line(small, 25, "changed = 1")
    commit(repo)
    for path in (new, small):
        context = build_context(repo, path, "terraform", path.read_text(), "main")
        assert context.shown == set(range(1, len(path.read_text().splitlines()) + 1))
        assert "..." not in context.text


def test_without_a_ref_the_whole_file_is_sent_as_before(repo):
    path = big_file(repo)
    context = build_context(repo, path, "terraform", path.read_text(), None)
    assert context.text.startswith('1: x1 = "1"') and not context.related


def test_refs_that_look_like_options_are_refused(repo):
    path = big_file(repo)
    with pytest.raises(ValueError, match="not a git ref"):
        changed_ranges(repo, path, "--output=/tmp/x")


def test_related_files(repo):
    (repo / "variables.tf").write_text('variable "a" {}')
    (repo / "outputs.tf").write_text('output "b" {}')
    chart = repo / "chart"
    (chart / "templates").mkdir(parents=True)
    (chart / "Chart.yaml").write_text("name: c")
    (chart / "values.yaml").write_text("replicas: 2")
    k8s = repo / "k8s"
    k8s.mkdir()
    (k8s / "deploy.yaml").write_text("apiVersion: apps/v1\nkind: Deployment\n")
    (k8s / "svc.yaml").write_text("apiVersion: v1\nkind: Service\n")
    (k8s / "cm.yaml").write_text("apiVersion: v1\nkind: ConfigMap\n")
    names = lambda files: [f.relative_to(repo).as_posix() for f in files]
    assert names(related_files(repo, repo / "main.tf", "terraform")) == ["variables.tf", "outputs.tf"]
    assert names(related_files(repo, repo / "variables.tf", "terraform")) == ["outputs.tf"]
    assert names(related_files(repo, chart / "templates/d.yaml", "helm")) == ["chart/values.yaml"]
    assert names(related_files(repo, k8s / "deploy.yaml", "kubernetes")) == ["k8s/svc.yaml"]
    assert names(related_files(repo, k8s / "cm.yaml", "kubernetes")) == []


def test_related_files_outside_the_reviewed_folder_or_symlinks_are_not_sent(repo, tmp_path_factory):
    secret = tmp_path_factory.mktemp("outside") / "values.yaml"
    secret.write_text("password: hunter2")
    (repo / "variables.tf").symlink_to(secret)
    assert related_files(repo, repo / "main.tf", "terraform") == []


def fake_model(calls, reply):
    return Model("fake", lambda system, user: calls.append(user) or Answer(reply, 10, 10))


def reply(evidence, line=1):
    return json.dumps({"findings": [
        {"line": line, "evidence": evidence, "severity": "high", "problem": "p", "fix": "f"}]})


def test_related_files_are_redacted_and_cannot_be_evidence(repo):
    path = big_file(repo)
    (repo / "variables.tf").write_text('db_password = "hunter2"\nregion = "eu-west-1"\n')
    start_change(repo)
    change_line(path, 250, 'x250 = "changed"')
    commit(repo)
    calls = []
    review = Review(files={path: "terraform"})
    ai.run_ai(review, repo, fake_model(calls, reply('region = "eu-west-1"')), 0, base="main")
    assert "Changed lines: 250" in calls[0]
    assert "Related file, context only: variables.tf" in calls[0]
    assert 'region = "eu-west-1"' in calls[0]
    assert "hunter2" not in calls[0]
    assert review.findings == [] and not review.errors


def test_evidence_must_be_a_line_that_was_sent(repo):
    path = big_file(repo)
    start_change(repo)
    change_line(path, 250, 'x250 = "changed"')
    commit(repo)
    for evidence, found in [('x1 = "1"', 0), ('x250 = "changed"', 1), ('x260 = "260"', 1)]:
        review = Review(files={path: "terraform"})
        ai.run_ai(review, repo, fake_model([], reply(evidence)), 0, base="main")
        assert len(review.findings) == found, evidence


def test_a_one_line_change_in_a_large_file_sends_far_less(repo):
    path = big_file(repo, lines=3000)
    start_change(repo)
    change_line(path, 1500, 'x1500 = "changed"')
    commit(repo)
    whole, diff = [], []
    ai.run_ai(Review(files={path: "terraform"}), repo, fake_model(whole, '{"findings": []}'), 0)
    ai.run_ai(Review(files={path: "terraform"}), repo, fake_model(diff, '{"findings": []}'), 0, base="main")
    assert len(diff[0]) * 20 < len(whole[0])


def test_cli_passes_changed_since_to_the_ai(repo, monkeypatch):
    path = big_file(repo)
    start_change(repo)
    change_line(path, 250, 'x250 = "changed"')
    commit(repo)
    calls = []
    monkeypatch.setattr(cli, "run_tools", lambda review, root: None)
    monkeypatch.setattr(cli, "connect", lambda: fake_model(calls, '{"findings": []}'))
    assert cli.main(["review", str(repo), "--ai", "--changed-since", "main"]) == 0
    assert len(calls) == 1 and "Changed lines: 250" in calls[0] and '1: x1 = "1"' not in calls[0]
