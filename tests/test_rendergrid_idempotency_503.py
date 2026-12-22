"""Official API idempotency header must survive a 503 retry."""
from unittest.mock import AsyncMock, MagicMock

import pytest

from bot.services.rendergrid_service import RenderGridClient


def _response(status, body, headers=None):
    value = MagicMock(status=status, headers=headers or {})
    value.text = AsyncMock(return_value=body)
    manager = MagicMock()
    manager.__aenter__ = AsyncMock(return_value=value)
    manager.__aexit__ = AsyncMock(return_value=False)
    return manager


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["stable-operation", None])
async def test_generation_503_reuses_documented_idempotency_header_and_body(monkeypatch, key):
    session = MagicMock()
    session.request.side_effect = [
        _response(503, '{"error":{"code":"ERR_PROVIDER_UNAVAILABLE"}}', {"Retry-After": "2"}),
        _response(202, '{"id":"one-creation","task_id":"one-creation","status":"queued"}'),
    ]
    manager = MagicMock()
    manager.__aenter__ = AsyncMock(return_value=session)
    manager.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr("aiohttp.ClientSession", MagicMock(return_value=manager))
    sleep = AsyncMock()
    monkeypatch.setattr("asyncio.sleep", sleep)
    client = RenderGridClient(api_key="synthetic-test", max_retries=1)
    result = await client.generate_image({"model": "nano-banana-pro", "prompt": "test"}, idempotency_key=key)
    assert result["id"] == "one-creation"
    first, again = session.request.call_args_list
    assert first.args == again.args
    assert first.kwargs["json"] == again.kwargs["json"]
    expected = first.kwargs["headers"]["X-Idempotency-Key"]
    assert expected and (key is None or expected == key)
    assert again.kwargs["headers"]["X-Idempotency-Key"] == expected
    assert "Idempotency-Key" not in first.kwargs["headers"]
    sleep.assert_awaited_once_with(2.0)
