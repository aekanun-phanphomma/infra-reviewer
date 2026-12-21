"""Several AI reviewers per file, the merge, the verifier and the team's knowledge folder."""
import json
import threading

import pytest

from infra_reviewer import ai
from infra_reviewer.config import load_config
from infra_reviewer.context import Context
from infra_reviewer.models import Finding, Review
from infra_reviewer.providers import Answer, Model

TEXT = 'resource "aws_s3_bucket" "logs" {\n  acl = "public-read"\n  bucket = "logs"\n}\n'


@pytest.fixture
def orchestra(monkeypatch):
    monkeypatch.setattr(ai, "REVIEWERS", ("security", "reliability", "cost"))
    monkeypatch.setattr(ai, "VERIFY", True)


def finding(line, severity="high", problem="p"):
    return Finding("main.tf", line, severity, "ai", problem, f"line {line}")


def found(evidence, severity="high", problem="bad"):
    return json.dumps({"findings": [{"line": 1, "evidence": evidence, "severity": severity,
                                     "problem": problem, "fix": "fix it"}]})


def model_by_prompt(replies, calls):
    """Answers by which reviewer or the verifier is asking, recognised from its system prompt."""
    lock = threading.Lock()

    def send(system, user):
        for marker, reply in replies.items():
            if marker in system:
                with lock:
                    calls.append(marker)
                return Answer(reply, 100, 10)
        raise AssertionError("unexpected prompt")
    return Model("fake", send)


def project(tmp_path):
    (tmp_path / "main.tf").write_text(TEXT)
    return Review(files={tmp_path / "main.tf": "terraform"})


MARKERS = {r: ai._built_in(f"reviewers/{r}").split("\n")[0]
           for r in ("security", "reliability", "cost", "standards")}
VERIFY_MARKER = ai._built_in("_verify").split("\n")[0]


def test_merge_keeps_one_finding_per_line_at_the_highest_severity():
    merged = ai.merge([("cost", finding(2, "low", "costly")), ("security", finding(2, "high", "open")),
                       ("reliability", finding(5, "medium"))])
    assert [(f.line, f.severity) for f in merged] == [(2, "high"), (5, "medium")]
    assert merged[0].problem == "[cost, security] open"


def test_merge_without_labels_leaves_the_problem_alone():
    assert ai.merge([("general", finding(2))], label=False)[0].problem == "p"


def test_verifier_can_drop_and_lower_but_never_raise():
    candidates = [finding(1, "medium"), finding(2, "high"), finding(3, "low")]
    kept = ai.parse_verdict(json.dumps({"keep": [{"id": 1, "severity": "high"}, {"id": 2, "severity": "low"}]}),
                            candidates)
    assert [(f.line, f.severity) for f in kept] == [(1, "medium"), (2, "low")]


def test_a_candidate_listed_twice_is_kept_once():
    assert len(ai.parse_verdict('{"keep": [{"id": 1}, {"id": 1}]}', [finding(1)])) == 1


@pytest.mark.parametrize("answer", ['{"keep": [{"id": 9}]}', '{"keep": [{"id": "1"}]}', '{"keep": [{"id": true}]}', "no", '{"x": 1}'])
def test_a_bad_verdict_is_an_error(answer):
    with pytest.raises((ValueError, KeyError, TypeError)):
        ai.parse_verdict(answer, [finding(1)])


def test_every_reviewer_sees_the_file_then_the_verifier_decides(tmp_path, orchestra):
    review, calls = project(tmp_path), []
    replies = {MARKERS["security"]: found('acl = "public-read"', "high", "public bucket"),
               MARKERS["reliability"]: '{"findings": []}',
               MARKERS["cost"]: found('acl = "public-read"', "low", "egress"),
               VERIFY_MARKER: json.dumps({"keep": [{"id": 1}]})}
    ai.run_ai(review, tmp_path, model_by_prompt(replies, calls), 0)
    assert sorted(calls) == sorted([MARKERS["security"], MARKERS["reliability"], MARKERS["cost"], VERIFY_MARKER])
    assert [(f.line, f.severity, f.problem) for f in review.findings] == [(2, "high", "[cost, security] public bucket")]
    assert not review.errors


def test_nothing_to_verify_means_no_verifier_call(tmp_path, orchestra):
    review, calls = project(tmp_path), []
    replies = {MARKERS[r]: '{"findings": []}' for r in ("security", "reliability", "cost")}
    ai.run_ai(review, tmp_path, model_by_prompt(replies, calls), 0)
    assert VERIFY_MARKER not in calls and not review.findings


def test_a_broken_verifier_keeps_the_findings_and_is_an_error(tmp_path, orchestra):
    review = project(tmp_path)
    replies = {MARKERS["security"]: found('acl = "public-read"'),
               MARKERS["reliability"]: '{"findings": []}', MARKERS["cost"]: '{"findings": []}',
               VERIFY_MARKER: "I think they are fine"}
    ai.run_ai(review, tmp_path, model_by_prompt(replies, []), 0)
    assert len(review.findings) == 1
    assert review.errors == ["ai: main.tf (verify): the answer was not in the expected JSON format"]


def test_one_broken_reviewer_is_an_error_naming_it(tmp_path, orchestra):
    review = project(tmp_path)
    replies = {MARKERS["security"]: found('acl = "public-read"'),
               MARKERS["reliability"]: "sorry", MARKERS["cost"]: '{"findings": []}',
               VERIFY_MARKER: json.dumps({"keep": []})}
    ai.run_ai(review, tmp_path, model_by_prompt(replies, []), 0)
    assert review.findings  # unverified, but still shown
    assert review.errors == ["ai: main.tf (reliability): the answer was not in the expected JSON format"]


def test_an_unknown_reviewer_is_an_error_not_a_crash(tmp_path):
    review = project(tmp_path)
    ai.run_ai(review, tmp_path, Model("fake", lambda *a: pytest.fail("asked")), 0, reviewers=("naming",))
    assert "no prompt for the reviewer 'naming'" in review.errors[0]


def test_a_team_can_add_its_own_reviewer(tmp_path):
    review, calls = project(tmp_path), []
    own = tmp_path / ".infra-reviewer/prompts/reviewers"
    own.mkdir(parents=True)
    (own / "naming.md").write_text("You check names only.\n")
    ai.run_ai(review, tmp_path, model_by_prompt({"You check names only.": '{"findings": []}'}, calls),
              0, reviewers=("naming",), verify=False)
    assert calls == ["You check names only."] and not review.errors


def test_knowledge_files_bring_in_the_standards_reviewer(tmp_path, orchestra):
    knowledge = tmp_path / ".infra-reviewer/knowledge"
    knowledge.mkdir(parents=True)
    (knowledge / "tagging.md").write_text("Every resource has an owner tag.\n")
    review, calls, systems = project(tmp_path), [], []
    model = model_by_prompt({MARKERS[r]: '{"findings": []}' for r in MARKERS}, calls)
    send = model.send
    model.send = lambda system, user: systems.append(system) or send(system, user)
    ai.run_ai(review, tmp_path, model, 0)
    assert MARKERS["standards"] in calls
    standards = next(s for s in systems if MARKERS["standards"] in s)
    assert "Every resource has an owner tag." in standards
    assert all("owner tag" not in s for s in systems if s is not standards)


def test_no_knowledge_folder_means_no_standards_reviewer(tmp_path):
    assert ai.load_knowledge(tmp_path) == ""


def test_links_in_the_knowledge_folder_are_refused(tmp_path):
    knowledge = tmp_path / ".infra-reviewer/knowledge"
    knowledge.mkdir(parents=True)
    (tmp_path / "secret.txt").write_text("x")
    (knowledge / "a.md").symlink_to(tmp_path / "secret.txt")
    with pytest.raises(ValueError, match="links"):
        ai.load_knowledge(tmp_path)
    review = project(tmp_path)
    ai.run_ai(review, tmp_path, Model("fake", lambda *a: Answer('{"findings": []}', 1, 1)), 0)
    assert any("links are not allowed" in e for e in review.errors)


def test_knowledge_has_a_size_limit(tmp_path):
    knowledge = tmp_path / ".infra-reviewer/knowledge"
    knowledge.mkdir(parents=True)
    (knowledge / "big.md").write_text("x" * (ai.MAX_KNOWLEDGE + 1))
    with pytest.raises(ValueError, match="keep standards short"):
        ai.load_knowledge(tmp_path)


def test_user_message_carries_environment_plan_and_known_findings():
    known = [Finding("main.tf", 3, "high", "checkov", "Bucket is\npublic", "acl")]
    text = ai.user_message("main.tf", Context("1: a", {1}), "production", known, ["db: destroy"])
    assert "Environment: production" in text
    assert "Terraform plan for this change:\n- db: destroy" in text
    assert "- line 3: Bucket is public" in text


@pytest.mark.parametrize("ai_block, error", [
    ({"reviewers": []}, "ai.reviewers"),
    ({"reviewers": ["Bad Name"]}, "ai.reviewers"),
    ({"verify": "yes"}, "ai.verify"),
    ({"model": "x"}, "ai may only set"),
])
def test_bad_ai_settings_are_refused(tmp_path, ai_block, error):
    (tmp_path / ".infra-reviewer").mkdir(exist_ok=True)
    (tmp_path / ".infra-reviewer/config.yaml").write_text(json.dumps({"ai": ai_block}))
    with pytest.raises(ValueError, match=error):
        load_config(tmp_path)


def test_ai_settings_are_read(tmp_path):
    (tmp_path / ".infra-reviewer").mkdir(exist_ok=True)
    (tmp_path / ".infra-reviewer/config.yaml").write_text(json.dumps({"ai": {"reviewers": ["security"], "verify": False}}))
    config = load_config(tmp_path)
    assert (config.reviewers, config.verify) == (("security",), False)
