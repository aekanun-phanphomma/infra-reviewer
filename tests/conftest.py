import pytest

from infra_reviewer import ai


@pytest.fixture(autouse=True)
def one_reviewer(monkeypatch):
    """Most tests check one model call per file; orchestrator tests opt back in."""
    monkeypatch.setattr(ai, "REVIEWERS", ("general",))
    monkeypatch.setattr(ai, "VERIFY", False)
