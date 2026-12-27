import json
from unittest.mock import AsyncMock

import pytest

from bot.services.neironych_text import NeironychText


class MockSession:
    def __init__(self, responses, calls):
        self.responses = iter(responses)
        self.calls = calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        result = next(self.responses)
        if isinstance(result, Exception):
            raise result
        self.status, self.data = result
        return self

    async def text(self):
        return json.dumps(self.data)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("NEIRONYCH_API_KEY", "fake-neironych")
    monkeypatch.setenv("NEIRONYCH_API_BASE_URL", "https://gateway.test/")
    monkeypatch.delenv("NEIRONYCH_TEXT_MODEL", raising=False)
    monkeypatch.setenv("NEIRONYCH_MEDIA_MODEL", "gpt-6.2-sol")
    return NeironychText()


@pytest.mark.asyncio
@pytest.mark.parametrize("as_json", [True, False])
async def test_text_contract_uses_separate_model_and_key(monkeypatch, client, as_json):
    calls = []
    response = (200, {"choices": [{"message": {"content": "answer"}, "finish_reason": "stop"}]})
    monkeypatch.setattr("aiohttp.ClientSession", lambda **_: MockSession([response], calls))
    assert await client.analyze_text(user_instruction="question", system_prompt="system", json_response=as_json) == "answer"
    url, options = calls[0]
    assert url == "https://gateway.test/v1/chat/completions"
    assert options["headers"]["Authorization"] == "Bearer fake-neironych"
    assert options["headers"]["Idempotency-Key"]
    assert options["allow_redirects"] is False
    body = options["json"]
    assert body["model"] == "qwen4-max"
    assert body["enable_thinking"] is False
    assert body["stream"] is False
    assert body["messages"] == [{"role": "system", "content": "system"}, {"role": "user", "content": "question"}]
    assert ("response_format" in body) is as_json
    if as_json:
        assert body["response_format"] == {"type": "json_object"}


@pytest.mark.asyncio
async def test_retry_503_keeps_model_and_key(monkeypatch, client):
    calls = []
    response = (200, {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})
    monkeypatch.setattr(client, "max_attempts", 2)
    monkeypatch.setattr("aiohttp.ClientSession", lambda **_: MockSession([(503, {}), response], calls))
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    assert await client.analyze_text(user_instruction="question") == "ok"
    assert len(calls) == 2
    assert calls[0] == calls[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [(402, {}), TimeoutError("private upstream error")])
async def test_payment_error_and_ambiguous_timeout_do_not_replay(monkeypatch, client, failure):
    calls = []
    monkeypatch.setattr("aiohttp.ClientSession", lambda **_: MockSession([failure], calls))
    with pytest.raises(RuntimeError, match="Text analysis"):
        await client.analyze_text(user_instruction="question")
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("data", [
    {"choices": [{"message": {"content": "partial"}, "finish_reason": "length"}]},
    {"choices": [{"message": {"content": ""}}]},
    {"choices": []},
])
async def test_invalid_results_are_not_returned(monkeypatch, client, data):
    calls = []
    monkeypatch.setattr("aiohttp.ClientSession", lambda **_: MockSession([(200, data)], calls))
    with pytest.raises(RuntimeError, match="Text analysis"):
        await client.analyze_text(user_instruction="question")
    assert len(calls) == 1


def test_no_openrouter_credential_fallback(monkeypatch):
    monkeypatch.delenv("NEIRONYCH_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "unused")
    assert not NeironychText().enabled
