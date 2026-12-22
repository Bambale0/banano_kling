"""A 503 during record lookup must retry the exact read, never generation POST."""
from unittest.mock import AsyncMock, MagicMock

import pytest

from bot.services.kie_market_service import KieMarketError, KieMarketService


def response(status, data, *, retry_after=None):
    value = MagicMock()
    value.status = status
    value.headers = {} if retry_after is None else {"Retry-After": retry_after}
    value.json = AsyncMock(return_value=data)
    manager = MagicMock()
    manager.__aenter__ = AsyncMock(return_value=value)
    manager.__aexit__ = AsyncMock(return_value=False)
    return manager


def service_with_responses(*responses):
    service = KieMarketService(api_key="synthetic-test")
    fake_session = MagicMock()
    fake_session.get.side_effect = responses
    service._get_session = AsyncMock(return_value=fake_session)
    return service, fake_session


@pytest.mark.asyncio
@pytest.mark.parametrize("status,body", [(503, {"code": 200, "data": {"state": "fail"}}), (200, {"code": 503})])
async def test_lookup_retries_same_read_on_transient_503(monkeypatch, status, body):
    success = {"code": 200, "data": {"taskId": "known-task", "state": "success"}}
    service, session = service_with_responses(response(status, body), response(200, success))
    sleep = AsyncMock()
    monkeypatch.setattr("asyncio.sleep", sleep)
    url = "https://api.kie.ai/api/v1/jobs/recordInfo"
    assert await service._get_json(url, params={"taskId": "known-task"}) == success
    assert session.get.call_count == 2
    first, second = session.get.call_args_list
    assert first.args == second.args == (url,)
    assert first.kwargs["params"] == second.kwargs["params"] == {"taskId": "known-task"}
    assert first.kwargs["headers"] == second.kwargs["headers"]
    assert 0 < second.kwargs["timeout"].total <= first.kwargs["timeout"].total <= 30
    session.post.assert_not_called()
    sleep.assert_awaited_once()


@pytest.mark.asyncio
async def test_lookup_exhaustion_cannot_accept_stale_success_body(monkeypatch):
    success = {"code": 200, "data": {"taskId": "known-task", "state": "success"}}
    service, session = service_with_responses(response(503, success), response(503, success))
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    with pytest.raises(KieMarketError):
        await service._get_json("https://api.kie.ai/api/v1/jobs/recordInfo", params={"taskId": "known-task"})
    assert session.get.call_count == 2
    session.post.assert_not_called()


@pytest.mark.asyncio
async def test_lookup_does_not_shorten_long_retry_after(monkeypatch):
    service, session = service_with_responses(response(503, {}, retry_after="60"))
    sleep = AsyncMock()
    monkeypatch.setattr("asyncio.sleep", sleep)
    with pytest.raises(KieMarketError):
        await service._get_json("https://api.kie.ai/api/v1/jobs/recordInfo", params={"taskId": "known-task"})
    assert session.get.call_count == 1
    sleep.assert_not_awaited()
    session.post.assert_not_called()


@pytest.mark.asyncio
async def test_ordinary_lookup_success_no_retry(monkeypatch):
    success = {"code": 200, "data": {"taskId": "known-task", "state": "success"}}
    service, session = service_with_responses(response(200, success))
    sleep = AsyncMock()
    monkeypatch.setattr("asyncio.sleep", sleep)
    assert await service._get_json("https://api.kie.ai/api/v1/jobs/recordInfo", params={"taskId": "known-task"}) == success
    assert session.get.call_count == 1
    sleep.assert_not_awaited()
    session.post.assert_not_called()


@pytest.mark.asyncio
async def test_lookup_honors_short_retry_after_without_parsing_503_html(monkeypatch):
    first = response(503, {}, retry_after="3")
    first.__aenter__.return_value.json.side_effect = ValueError("HTML proxy error")
    success = {"code": 200, "data": {"taskId": "known-task", "state": "success"}}
    service, session = service_with_responses(first, response(200, success))
    sleep = AsyncMock()
    monkeypatch.setattr("asyncio.sleep", sleep)
    assert await service._get_json("https://api.kie.ai/api/v1/jobs/recordInfo", params={"taskId": "known-task"}) == success
    first.__aenter__.return_value.json.assert_not_awaited()
    sleep.assert_awaited_once_with(3.0)
    assert session.get.call_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("retry_after", ["invalid", "NaN", "Infinity", "60"])
async def test_lookup_unusable_backoff_defers_to_normal_poll(monkeypatch, retry_after):
    service, session = service_with_responses(response(503, {}, retry_after=retry_after))
    sleep = AsyncMock()
    monkeypatch.setattr("asyncio.sleep", sleep)
    with pytest.raises(KieMarketError):
        await service._get_json("https://api.kie.ai/api/v1/jobs/recordInfo")
    assert session.get.call_count == 1
    sleep.assert_not_awaited()


@pytest.mark.asyncio
async def test_kling_status_read_retries_503_without_relaunching(monkeypatch):
    from bot.services.kling_service import KlingService

    success = {"code": 200, "data": {"taskId": "known-task", "state": "success"}}
    _, session = service_with_responses(response(503, {}), response(200, success))
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=session)
    context.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr("aiohttp.ClientSession", MagicMock(return_value=context))
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    service = KlingService(kie_key="synthetic-test")
    assert await service._kie_get(service.RECORD_INFO_ENDPOINT, {"taskId": "known-task"}) == success
    assert session.get.call_count == 2
    assert session.get.call_args_list[0].kwargs["params"] == session.get.call_args_list[1].kwargs["params"]
    session.post.assert_not_called()


@pytest.mark.asyncio
async def test_kling_status_read_does_not_retry_other_http_error(monkeypatch):
    from bot.services.kling_service import KlingService

    _, session = service_with_responses(response(403, {"code": 200, "data": {"state": "success"}}))
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=session)
    context.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr("aiohttp.ClientSession", MagicMock(return_value=context))
    sleep = AsyncMock()
    monkeypatch.setattr("asyncio.sleep", sleep)
    service = KlingService(kie_key="synthetic-test")
    assert await service._kie_get(service.RECORD_INFO_ENDPOINT, {"taskId": "known-task"}) is None
    assert session.get.call_count == 1
    sleep.assert_not_awaited()
    session.post.assert_not_called()
