"""Each provider's real SDK talks to a local fake server: checks the URL, login and body."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from infra_reviewer.providers import ProviderError, connect


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    for name in ("PROVIDER", "MODEL", "ENDPOINT", "API_KEY"):
        monkeypatch.delenv(f"INFRA_REVIEWER_{name}", raising=False)
    for name in ("AWS_REGION", "AWS_DEFAULT_REGION", "AWS_PROFILE", "AWS_BEARER_TOKEN_BEDROCK"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "none"))


def setup(monkeypatch, **values):
    for name, value in values.items():
        monkeypatch.setenv(f"INFRA_REVIEWER_{name}", value)


@pytest.fixture
def server():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            httpd.seen = (self.path, self.headers, body)
            reply = json.dumps(httpd.reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    httpd.url = f"http://127.0.0.1:{httpd.server_port}"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd
    httpd.shutdown()


OPENAI_REPLY = {"usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}, "id": "1", "object": "chat.completion", "created": 1, "model": "m", "choices": [
    {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "hi"}}]}


def claude_reply(stop_reason="end_turn"):
    return {"id": "1", "type": "message", "role": "assistant", "model": "m",
            "content": [{"type": "text", "text": "hi"}], "stop_reason": stop_reason,
            "stop_sequence": None, "usage": {"input_tokens": 7, "output_tokens": 3}}


def test_azure_with_identity(monkeypatch, server):
    monkeypatch.setattr("azure.identity.DefaultAzureCredential", lambda: None)
    monkeypatch.setattr("azure.identity.get_bearer_token_provider", lambda c, scope: lambda: "entra")
    setup(monkeypatch, PROVIDER="azure", ENDPOINT=server.url + "/", MODEL="my-deployment")
    server.reply = OPENAI_REPLY
    assert connect().ask("s", "u") == "hi"
    path, headers, body = server.seen
    assert path == "/openai/v1/chat/completions"
    assert headers["Authorization"] == "Bearer entra"
    assert body["model"] == "my-deployment"


def test_azure_with_key(monkeypatch, server):
    setup(monkeypatch, PROVIDER="azure", ENDPOINT=server.url, MODEL="d", API_KEY="k")
    server.reply = OPENAI_REPLY
    model = connect()
    assert model.ask("s", "u") == "hi"
    assert (model.input_tokens, model.output_tokens) == (7, 3)
    assert server.seen[1]["Authorization"] == "Bearer k"


def test_aws_with_identity(monkeypatch, server):
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "session")
    monkeypatch.setenv("ANTHROPIC_BEDROCK_MANTLE_BASE_URL", server.url + "/anthropic")
    setup(monkeypatch, PROVIDER="aws")
    server.reply = claude_reply()
    assert connect().ask("s", "u") == "hi"
    path, headers, body = server.seen
    assert path == "/anthropic/v1/messages"
    assert headers["Authorization"].startswith("AWS4-HMAC-SHA256")
    assert headers["X-Amz-Security-Token"] == "session"
    assert (body["model"], body["system"]) == ("anthropic.claude-haiku-5-5", "s")


def test_aws_with_key_and_a_cut_off_answer(monkeypatch, server):
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("ANTHROPIC_BEDROCK_MANTLE_BASE_URL", server.url)
    setup(monkeypatch, PROVIDER="aws", API_KEY="k")
    server.reply = claude_reply("max_tokens")
    with pytest.raises(ProviderError, match="max_tokens"):
        model = connect()
        model.ask("s", "u")
    assert (model.input_tokens, model.output_tokens) == (7, 3)
    assert server.seen[1]["Authorization"] == "Bearer k"


@pytest.mark.parametrize("values, message", [
    ({}, "INFRA_REVIEWER_API_KEY"),
    ({"PROVIDER": "azure"}, "INFRA_REVIEWER_ENDPOINT"),
    ({"PROVIDER": "gcp"}, "openai, azure, aws"),
])
def test_wrong_setup_is_explained(monkeypatch, values, message):
    setup(monkeypatch, **values)
    with pytest.raises(ValueError, match=message):
        connect()


def test_aws_needs_a_region(monkeypatch):
    setup(monkeypatch, PROVIDER="aws", API_KEY="k")
    with pytest.raises(Exception, match="region"):
        connect()
