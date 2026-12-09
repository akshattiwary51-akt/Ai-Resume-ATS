"""Mocked unit tests for the Groq provider. No network, no key needed."""
import logging
import types

import pytest
from pydantic import BaseModel

from backend.services import groq_provider as gp

pytestmark = pytest.mark.unit


class APITimeoutError(Exception):
    pass


class RateLimitError(Exception):
    def __init__(self, retry_after=None):
        super().__init__("rate limited")
        self.response = types.SimpleNamespace(headers={"retry-after": retry_after} if retry_after else {})


class BadRequestError(Exception):
    status_code = 400


def _reply(content, finish="stop"):
    msg = types.SimpleNamespace(content=content)
    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg, finish_reason=finish)])


class FakeClient:
    def __init__(self, *steps):
        self.steps = list(steps)
        self.calls = 0
        self.last_messages = None
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls += 1
        self.last_messages = kw["messages"]
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if isinstance(step, Exception):
            raise step
        return step


class Out(BaseModel):
    value: int


def provider(client, **kw):
    sleeps = []
    p = gp.GroqProvider(lambda: client, sleep=sleeps.append, **kw)
    p.sleeps = sleeps
    return p


def test_success_structured():
    c = FakeClient(_reply('```json\n{"value": 3}\n```'))
    assert provider(c).complete_model("s", "u", Out).value == 3
    assert c.calls == 1


def test_invalid_json_then_repair_succeeds():
    c = FakeClient(_reply("not json"), _reply('{"value": 1}'))
    assert provider(c).complete_model("s", "u", Out).value == 1
    assert "ONLY the JSON" in c.last_messages[1]["content"]


def test_invalid_json_twice_raises_response_error():
    c = FakeClient(_reply("nope"))
    with pytest.raises(gp.ProviderResponseError):
        provider(c).complete_model("s", "u", Out)
    assert c.calls == 2


def test_malformed_schema_raises():
    c = FakeClient(_reply('{"value": "abc"}'))
    with pytest.raises(gp.ProviderResponseError):
        provider(c).complete_model("s", "u", Out)


def test_empty_response():
    with pytest.raises(gp.ProviderResponseError):
        provider(FakeClient(_reply("  "))).complete("s", "u")


def test_truncated_response():
    with pytest.raises(gp.ProviderResponseError):
        provider(FakeClient(_reply('{"value":', finish="length"))).complete("s", "u")


def test_timeout_retries_then_succeeds_with_backoff():
    c = FakeClient(APITimeoutError(), APITimeoutError(), _reply("ok"))
    p = provider(c)
    assert p.complete("s", "u") == "ok"
    assert p.sleeps == [1.0, 2.0]


def test_timeout_retry_exhaustion_is_bounded():
    c = FakeClient(APITimeoutError())
    p = provider(c, max_attempts=3)
    with pytest.raises(gp.ProviderTransientError):
        p.complete("s", "u")
    assert c.calls == 3 and len(p.sleeps) == 2


def test_rate_limit_honours_capped_retry_after():
    c = FakeClient(RateLimitError("500"), _reply("ok"))
    p = provider(c, max_retry_after=7)
    assert p.complete("s", "u") == "ok"
    assert p.sleeps == [7.0]


def test_rate_limit_exhaustion():
    c = FakeClient(RateLimitError("1"))
    with pytest.raises(gp.ProviderRateLimited) as info:
        provider(c, max_attempts=2).complete("s", "u")
    assert info.value.retry_after == 1.0
    assert c.calls == 2


def test_non_retryable_error_not_retried():
    c = FakeClient(BadRequestError("bad"))
    with pytest.raises(gp.ProviderError):
        provider(c).complete("s", "u")
    assert c.calls == 1


def test_missing_key(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(gp, "_client", None)
    p = gp.GroqProvider(sleep=lambda s: None)
    assert p.available() is False
    with pytest.raises(gp.ProviderUnavailable):
        p.complete("s", "u")


def test_model_is_configurable(monkeypatch):
    monkeypatch.setenv("GROQ_MODEL", "custom-model")
    assert gp.GroqProvider(lambda: None).model == "custom-model"


def test_rewrite_bullet_sends_only_the_bullet():
    c = FakeClient(_reply('{"rewritten_bullet": "Built APIs", "action_verb": "Built"}'))
    out = provider(c).rewrite_bullet("Worked on APIs", role="Engineer")
    assert out.rewritten_bullet == "Built APIs"
    sent = c.last_messages[1]["content"]
    assert "Worked on APIs" in sent and len(sent) < 300


def test_logs_never_contain_prompt_or_key(caplog):
    secret = "gsk_" + "A" * 24
    c = FakeClient(APITimeoutError(secret + " resume text John Doe"))
    caplog.set_level(logging.DEBUG, logger="ats_resume_scorer")
    with pytest.raises(gp.ProviderTransientError) as info:
        provider(c, max_attempts=2).complete("s", "SECRET RESUME CONTENT")
    text = caplog.text + str(info.value)
    assert secret not in text and "SECRET RESUME" not in text and "John Doe" not in text


def test_redact():
    assert "gsk_" not in gp.redact("key gsk_abcdefghijklmnop here")


def test_extract_json_tolerates_prose():
    assert gp.extract_json('Sure! {"a": 1} hope that helps') == {"a": 1}
    assert gp.extract_json("[1,2]") is None
