"""One way to ask a model, whichever cloud it runs on.

Set INFRA_REVIEWER_PROVIDER (openai, azure or aws) and, if needed, INFRA_REVIEWER_MODEL.
Azure and AWS use the identity of the machine unless INFRA_REVIEWER_API_KEY is set.
"""
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

TIMEOUT = 120


class ProviderError(Exception):
    """The model could not be reached or did not finish its answer."""


@dataclass(frozen=True)
class Answer:
    text: str
    input_tokens: int
    output_tokens: int
    stopped: str | None = None  # why the answer is not complete


@dataclass
class Model:
    id: str  # provider, endpoint and model name: part of the cache key
    send: Callable[[str, str], Answer]
    input_tokens: int = 0
    output_tokens: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def ask(self, system: str, user: str) -> str:
        try:
            answer = self.send(system, user)
        except Exception as error:  # each SDK and login library has its own errors
            raise ProviderError(f"{type(error).__name__}: {error}") from error
        with self.lock:  # reviewers ask at the same time
            self.input_tokens += answer.input_tokens  # an answer we cannot use is still billed
            self.output_tokens += answer.output_tokens
        if answer.stopped:
            raise ProviderError(f"the model stopped early: {answer.stopped}")
        return answer.text


def _openai_style(client, model: str) -> Callable[[str, str], Answer]:
    def send(system: str, user: str) -> Answer:
        response = client.chat.completions.create(
            model=model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        )
        choice, usage = response.choices[0], response.usage
        return Answer(choice.message.content or "", usage.prompt_tokens, usage.completion_tokens,
                      None if choice.finish_reason == "stop" else choice.finish_reason)
    return send


def _openai(model: str | None, key: str | None) -> Model:
    from openai import OpenAI

    if not key:
        raise ValueError("provider openai needs INFRA_REVIEWER_API_KEY")
    model = model or "gpt-6-luna"
    client = OpenAI(api_key=key, base_url="https://api.openai.com/v1", timeout=TIMEOUT)
    return Model(f"openai/{model}", _openai_style(client, model))


def _azure(model: str | None, key: str | None) -> Model:
    from openai import OpenAI

    endpoint = os.environ.get("INFRA_REVIEWER_ENDPOINT", "").rstrip("/")
    if not endpoint or not model:
        raise ValueError("provider azure needs INFRA_REVIEWER_ENDPOINT and "
                         "INFRA_REVIEWER_MODEL (the deployment name)")
    if not key:
        from azure.identity import DefaultAzureCredential, get_bearer_token_provider

        key = get_bearer_token_provider(DefaultAzureCredential(), "https://ai.azure.com/.default")
        key()  # log in now: a GitHub OIDC login must be used within minutes
    client = OpenAI(api_key=key, base_url=f"{endpoint}/openai/v1/", timeout=TIMEOUT)
    return Model(f"azure/{endpoint}/{model}", _openai_style(client, model))


def _aws(model: str | None, key: str | None) -> Model:
    from anthropic import AnthropicBedrockMantle

    model = model or "anthropic.claude-haiku-5-5"
    client = AnthropicBedrockMantle(api_key=key, timeout=TIMEOUT)  # region: AWS_REGION

    def send(system: str, user: str) -> Answer:
        response = client.messages.create(
            model=model, max_tokens=16_000, system=system,
            messages=[{"role": "user", "content": user}],
        )
        text = "".join(block.text for block in response.content if block.type == "text")
        return Answer(text, response.usage.input_tokens, response.usage.output_tokens,
                      None if response.stop_reason == "end_turn" else response.stop_reason)
    return Model(f"aws/{client.aws_region}/{model}", send)


PROVIDERS = {"openai": _openai, "azure": _azure, "aws": _aws}


def connect() -> Model:
    name = os.environ.get("INFRA_REVIEWER_PROVIDER") or "openai"
    if name not in PROVIDERS:
        raise ValueError(f"INFRA_REVIEWER_PROVIDER must be one of: {', '.join(PROVIDERS)}")
    try:
        return PROVIDERS[name](os.environ.get("INFRA_REVIEWER_MODEL") or None,
                               os.environ.get("INFRA_REVIEWER_API_KEY") or None)
    except ImportError as error:
        raise ValueError(f'run: pip install "infra-reviewer[{name}]" ({error})') from error
