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


def _receipt(headers):
    import hashlib
    from uuid import uuid4

    return {
        "Content-Type": "application/json",
        "X-Request-Id": str(uuid4()),
        "X-Submission-State": "not-accepted-v1",
        "X-Client-Request-Id": headers["Idempotency-Key"],
        "X-Idempotency-Key-Sha256": hashlib.sha256(headers["Idempotency-Key"].encode()).hexdigest(),
    }


class ReceiptSession(MockSession):
    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        result = next(self.responses)
        if isinstance(result, Exception):
            raise result
        self.status, self.data, response_headers = result
        self.headers = response_headers(kwargs["headers"]) if callable(response_headers) else response_headers
        return self


def _unavailable():
    return (503, {"detail": "provider_temporarily_unavailable"}, _receipt)


def _chat_ok():
    return (200, {"choices": [{"message": {"content": "answer"}, "finish_reason": "stop"}]}, {})


def _gpt_ok():
    return (200, {"status": "completed", "output": [
        {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "answer"}]}
    ]}, {})


@pytest.mark.asyncio
@pytest.mark.parametrize("as_json", [True, False])
async def test_confirmed_admission_refusal_routes_qwen4_qwen38_then_gpt(monkeypatch, client, as_json):
    calls = []
    monkeypatch.setattr("aiohttp.ClientSession", lambda **_: ReceiptSession(
        [_unavailable(), _unavailable(), _gpt_ok()], calls
    ))
    assert await client.analyze_text(user_instruction="question", system_prompt="system", json_response=as_json) == "answer"
    assert [opts["json"]["model"] for _, opts in calls] == ["qwen4-max", "qwen3.8-max", "gpt-6.2-sol"]
    keys = [opts["headers"]["Idempotency-Key"] for _, opts in calls]
    assert len(set(keys)) == 3
    assert all(opts["headers"]["X-Client-Request-Id"] == key for (_, opts), key in zip(calls, keys))
    assert all(opts["allow_redirects"] is False for _, opts in calls)
    assert calls[0][1]["headers"]["X-Submission-Receipt"] == calls[1][1]["headers"]["X-Submission-Receipt"] == "v1"
    assert calls[1][0].endswith("/v1/chat/completions")
    assert calls[2][0].endswith("/v1/responses")
    body = calls[2][1]["json"]
    assert body["input"] == [{"role": "system", "content": "system"}, {"role": "user", "content": "question"}]
    assert body["reasoning"] == {"effort": "low"}
    assert ("text" in body) is as_json
    assert "messages" not in body and "enable_thinking" not in body and "max_tokens" not in body


@pytest.mark.asyncio
async def test_stops_at_successful_qwen38(monkeypatch, client):
    calls = []
    monkeypatch.setattr("aiohttp.ClientSession", lambda **_: ReceiptSession([_unavailable(), _chat_ok()], calls))
    assert await client.analyze_text(user_instruction="question") == "answer"
    assert [opts["json"]["model"] for _, opts in calls] == ["qwen4-max", "qwen3.8-max"]


@pytest.mark.asyncio
async def test_models_not_available_can_advance_to_gpt(monkeypatch, client):
    from uuid import uuid4

    calls = []
    unavailable_model = (404, {"detail": "model_not_available"}, {
        "Content-Type": "application/json", "X-Request-Id": str(uuid4())
    })
    monkeypatch.setattr("aiohttp.ClientSession", lambda **_: ReceiptSession(
        [_unavailable(), unavailable_model, _gpt_ok()], calls
    ))
    assert await client.analyze_text(user_instruction="question") == "answer"
    assert [opts["json"]["model"] for _, opts in calls] == ["qwen4-max", "qwen3.8-max", "gpt-6.2-sol"]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [
    (503, {"detail": "provider_temporarily_unavailable"}, {}),
    (503, {"detail": "provider_temporarily_unavailable"}, lambda h: {**_receipt(h), "X-Idempotency-Key-Sha256": "bad"}),
    (503, {"detail": "provider_temporarily_unavailable"}, lambda h: {**_receipt(h), "X-Client-Request-Id": "other"}),
    (503, {"error": {"type": "provider_temporarily_unavailable"}, "request_id": "a403a0e9-be85-437c-ba8c-fb1033b4e024"}, {}),
    (404, {"detail": "other"}, {}),
    (402, {"detail": "insufficient_balance"}, {}),
    TimeoutError("ambiguous response"),
])
async def test_uncertain_or_financial_failure_never_changes_model(monkeypatch, client, failure):
    calls = []
    monkeypatch.setattr(client, "max_attempts", 1)
    monkeypatch.setattr("aiohttp.ClientSession", lambda **_: ReceiptSession([failure], calls))
    with pytest.raises(RuntimeError, match="Text analysis"):
        await client.analyze_text(user_instruction="question")
    assert len(calls) == 1
    assert calls[0][1]["json"]["model"] == "qwen4-max"


@pytest.mark.asyncio
async def test_second_route_timeout_does_not_launch_gpt(monkeypatch, client):
    calls = []
    monkeypatch.setattr("aiohttp.ClientSession", lambda **_: ReceiptSession(
        [_unavailable(), TimeoutError("ambiguous response")], calls
    ))
    with pytest.raises(RuntimeError, match="Text analysis unavailable"):
        await client.analyze_text(user_instruction="question")
    assert [opts["json"]["model"] for _, opts in calls] == ["qwen4-max", "qwen3.8-max"]


@pytest.mark.asyncio
async def test_generic_retry_inside_fallback_keeps_the_same_key(monkeypatch, client):
    calls = []
    monkeypatch.setattr(client, "max_attempts", 2)
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    monkeypatch.setattr("aiohttp.ClientSession", lambda **_: ReceiptSession(
        [_unavailable(), (503, {}, {}), _chat_ok()], calls
    ))
    assert await client.analyze_text(user_instruction="question") == "answer"
    assert calls[1] == calls[2]
    assert calls[0][1]["headers"]["Idempotency-Key"] != calls[1][1]["headers"]["Idempotency-Key"]


@pytest.mark.asyncio
async def test_404_after_ambiguous_retry_does_not_prove_non_acceptance(monkeypatch, client):
    from uuid import uuid4

    calls = []
    monkeypatch.setattr(client, "max_attempts", 2)
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    unavailable_model = (404, {"detail": "model_not_available"}, {
        "Content-Type": "application/json", "X-Request-Id": str(uuid4())
    })
    monkeypatch.setattr("aiohttp.ClientSession", lambda **_: ReceiptSession(
        [(503, {}, {}), unavailable_model], calls
    ))
    with pytest.raises(RuntimeError, match="Text analysis HTTP 404"):
        await client.analyze_text(user_instruction="question")
    assert calls[0] == calls[1]


def test_fallback_chain_is_configurable_and_bounded(monkeypatch):
    monkeypatch.setenv("NEIRONYCH_TEXT_MODEL", "qwen4-max")
    monkeypatch.setenv("NEIRONYCH_TEXT_FALLBACK_MODELS", "gpt-6.2-sol")
    assert NeironychText().fallback_models == ("gpt-6.2-sol",)
    monkeypatch.setenv("NEIRONYCH_TEXT_FALLBACK_MODELS", "")
    assert NeironychText().fallback_models == ()
    monkeypatch.setenv("NEIRONYCH_TEXT_FALLBACK_MODELS", "unknown")
    assert NeironychText().fallback_models == ()


@pytest.mark.asyncio
@pytest.mark.parametrize("data", [
    {"status": "incomplete", "output": []},
    {"status": "completed", "output": [{"type": "message", "role": "assistant", "content": [{"type": "refusal", "refusal": "no"}]}]},
])
async def test_invalid_gpt_response_does_not_redo_paid_work(monkeypatch, client, data):
    calls = []
    monkeypatch.setattr("aiohttp.ClientSession", lambda **_: ReceiptSession(
        [_unavailable(), _unavailable(), (200, data, {})], calls
    ))
    with pytest.raises(RuntimeError, match="Text analysis returned invalid response"):
        await client.analyze_text(user_instruction="question")
    assert len(calls) == 3


@pytest.mark.asyncio
async def test_exhausted_text_route_refunds_once_without_showing_internal_error(monkeypatch):
    from types import SimpleNamespace

    from bot.handlers import prompt_analyzer_v2 as handler

    charge = object()
    reserve = AsyncMock(return_value=charge)
    refund = AsyncMock()
    safe_edit = AsyncMock()
    monkeypatch.setattr(handler, "reserve_photo_prompt_charge", reserve)
    monkeypatch.setattr(handler, "refund_photo_prompt_charge", refund)
    monkeypatch.setattr(handler, "_safe_edit_or_answer", safe_edit)
    monkeypatch.setattr(handler.prompt_analyzer_v2_service, "analyze_prompt",
                        AsyncMock(side_effect=RuntimeError("Text analysis HTTP 503")))
    message = SimpleNamespace(text="Красивый пейзаж", from_user=SimpleNamespace(id=1), answer=AsyncMock())
    state = SimpleNamespace(clear=AsyncMock())
    await handler.analyze_text_prompt_v2(message, state)
    reserve.assert_awaited_once_with(1)
    refund.assert_awaited_once_with(charge)
    assert "503" not in safe_edit.await_args.args[2]
    assert "Попробуйте позже" in safe_edit.await_args.args[2]
    state.clear.assert_awaited_once()


@pytest.mark.asyncio
async def test_successful_text_route_reserves_once_and_does_not_refund(monkeypatch):
    from types import SimpleNamespace

    from bot.handlers import prompt_analyzer_v2 as handler

    charge = object()
    reserve = AsyncMock(return_value=charge)
    refund = AsyncMock()
    send = AsyncMock()
    monkeypatch.setattr(handler, "reserve_photo_prompt_charge", reserve)
    monkeypatch.setattr(handler, "refund_photo_prompt_charge", refund)
    monkeypatch.setattr(handler, "_send_prompt_result", send)
    monkeypatch.setattr(handler.prompt_analyzer_v2_service, "analyze_prompt",
                        AsyncMock(return_value={"prompt_ru": "Пейзаж", "prompt_en": "Landscape", "provider": "gpt-6.2-sol"}))
    message = SimpleNamespace(text="Красивый пейзаж", from_user=SimpleNamespace(id=1),
                              answer=AsyncMock(return_value=SimpleNamespace(delete=AsyncMock())))
    state = SimpleNamespace(clear=AsyncMock())
    await handler.analyze_text_prompt_v2(message, state)
    reserve.assert_awaited_once_with(1)
    refund.assert_not_awaited()
    send.assert_awaited_once()
    assert "gpt-6.2-sol" not in handler._format_prompt_result_text(send.await_args.args[1])
    state.clear.assert_awaited_once()
