from unittest.mock import AsyncMock

import pytest

from bot.services.happywan_neironych import compile_payload, is_native_id, native_id


def test_native_text_payload_and_identity():
    body = compile_payload({"prompt": "cup", "reference_task_type": "auto", "duration": 5,
                            "resolution": "720P", "aspect_ratio": "9:16", "audio": False}, "happywan")
    assert body == {"model": "happywan", "prompt": "cup", "duration": 5,
                    "resolution": "720p", "aspect_ratio": "9:16", "generate_audio": False}
    assert is_native_id(native_id("wan3_a"))
    assert native_id("wan3_a") != native_id("web_a")
    assert not is_native_id("legacy-kie-id")


def test_edit_omits_duration_ratio_seed_and_uses_reference_objects():
    body = compile_payload({"prompt": "Make warmer", "reference_task_type": "edit", "duration": -1,
                            "resolution": "1080P", "aspect_ratio": "adaptive", "audio": True,
                            "reference_video_urls": ["https://example.com/a.mp4"]}, "happywan")
    assert body == {"model": "happywan", "prompt": "Make warmer", "resolution": "1080p",
                    "generate_audio": True, "omni_reference_task_type": "edit",
                    "reference_videos": [{"url": "https://example.com/a.mp4"}]}


def test_unverified_modes_do_not_silently_change_semantics():
    base = {"prompt": "cup", "reference_task_type": "auto", "duration": 5,
            "resolution": "720P", "aspect_ratio": "adaptive", "audio": True}
    assert compile_payload(dict(base, first_frame_url="https://example.com/a.png"), "happywan") is None
    assert compile_payload(dict(base, duration=-1), "happywan") is None
    assert compile_payload(dict(base, reference_task_type="extend"), "happywan") is None


@pytest.fixture
def native(monkeypatch):
    from bot.services import happywan_neironych
    monkeypatch.setenv("NEIRONYCH_API_KEY", "synthetic-only")
    clock = [1000]
    monkeypatch.setattr(happywan_neironych, "_now", lambda: clock[0])
    return happywan_neironych, clock


@pytest.mark.asyncio
async def test_receipt_saved_before_acceptance_and_terminal_status(native, monkeypatch):
    service, _ = native
    body = {"model": "happywan", "prompt": "cup", "duration": 5}
    operation = await service.register("test-success", body)
    key = operation.removeprefix(service.PREFIX)

    async def request(method, origin, path, **kwargs):
        record = await service._record(operation)
        if method == "POST":
            assert record["attempts"] == 1
            assert kwargs["key"] == key
            assert kwargs["body"] == record["payload"].encode()
            return 202, {"request_id": "video-1", "client_request_id": key}
        assert path == "/v1/videos/video-1"
        return 200, {"request_id": "video-1", "client_request_id": key, "status": "done"}

    mock = AsyncMock(side_effect=request)
    monkeypatch.setattr(service, "_request_json", mock)
    assert await service.advance(operation) == "accepted"
    assert await service.receipt_for(operation) == ("video-1", "happywan")
    assert await service.advance(operation) == "accepted"
    assert (await service.get_task_status(operation))["state"] == "success"
    assert mock.await_count == 2


@pytest.mark.parametrize("status", [401, 402, 403, 422])
@pytest.mark.asyncio
async def test_first_definitive_rejection(native, monkeypatch, status):
    service, _ = native
    operation = await service.register("test-reject", {"model": "happywan"})
    mock = AsyncMock(side_effect=service.APIError(status))
    monkeypatch.setattr(service, "_request_json", mock)
    assert await service.advance(operation) == "rejected"
    assert await service.advance(operation) == "rejected"
    assert mock.await_count == 1


@pytest.mark.asyncio
async def test_timeout_recovers_receipt_without_post_replay(native, monkeypatch):
    service, clock = native
    operation = await service.register("test-timeout", {"model": "happywan"})
    key = operation.removeprefix(service.PREFIX)
    mock = AsyncMock(side_effect=[TimeoutError(), (200, {
        "id": "recovered", "client_request_id": key, "model_slug": "happywan",
    })])
    monkeypatch.setattr(service, "_request_json", mock)
    assert await service.advance(operation) == "uncertain"
    clock[0] += 12
    assert await service.advance(operation) == "accepted"
    assert await service.receipt_for(operation) == ("recovered", "happywan")
    assert [c.args[0] for c in mock.await_args_list] == ["POST", "GET"]


@pytest.mark.asyncio
async def test_rate_limit_and_same_bytes_on_retry(native, monkeypatch):
    service, clock = native
    operation = await service.register("test-429", {"model": "happywan", "prompt": "тест"})
    mock = AsyncMock(side_effect=[service.APIError(429, 45), service.APIError(404),
                                 (202, {"request_id": "retried"})])
    monkeypatch.setattr(service, "_request_json", mock)
    assert await service.advance(operation) == "uncertain"
    clock[0] += 44
    assert await service.advance(operation) == "uncertain"
    assert mock.await_count == 1
    clock[0] += 1
    assert await service.advance(operation) == "accepted"
    first, lookup, second = mock.await_args_list
    assert lookup.args[0] == "GET"
    assert first.kwargs == second.kwargs
    with pytest.raises(RuntimeError, match="intent mismatch"):
        await service.register("test-429", {"model": "happywan", "prompt": "changed"})


@pytest.mark.asyncio
async def test_later_rejection_does_not_refund_ambiguous_request(native, monkeypatch):
    service, clock = native
    monkeypatch.setenv("NEIRONYCH_HAPPYWAN_SUBMIT_ATTEMPTS", "2")
    operation = await service.register("test-500", {"model": "happywan"})
    mock = AsyncMock(side_effect=[service.APIError(503), service.APIError(404),
                                 service.APIError(402), service.APIError(404)])
    monkeypatch.setattr(service, "_request_json", mock)
    assert await service.advance(operation) == "uncertain"
    clock[0] += 12
    assert await service.advance(operation) == "uncertain"
    clock[0] += 12
    assert await service.advance(operation) == "uncertain"
    assert [c.args[0] for c in mock.await_args_list] == ["POST", "GET", "POST", "GET"]


@pytest.mark.parametrize("terminal", ["failed", "expired"])
@pytest.mark.asyncio
async def test_status_binding_and_failures(native, monkeypatch, terminal):
    service, _ = native
    operation = await service.register("test-status", {"model": "happywan"})
    key = operation.removeprefix(service.PREFIX)
    mock = AsyncMock(side_effect=[
        (202, {"request_id": "vid"}),
        (200, {"request_id": "other", "client_request_id": key, "status": "done"}),
        (200, {"request_id": "vid", "client_request_id": key, "status": terminal}),
    ])
    monkeypatch.setattr(service, "_request_json", mock)
    assert await service.advance(operation) == "accepted"
    assert await service.get_task_status(operation) is None
    assert (await service.get_task_status(operation))["state"] == "failed"


@pytest.mark.asyncio
async def test_no_kie_fallback_after_native_timeout(native, monkeypatch):
    service, _ = native
    from bot.services.happywan_transport import submit_happywan
    from bot.services.kie_market_service import kie_market_service
    monkeypatch.setattr(service, "available", AsyncMock(return_value=True))
    monkeypatch.setattr(service, "_request_json", AsyncMock(side_effect=TimeoutError()))
    kie = AsyncMock()
    monkeypatch.setattr(kie_market_service, "_post_json", kie)
    wire = {"prompt": "cup", "reference_task_type": "auto", "duration": 5,
            "resolution": "720P", "aspect_ratio": "9:16", "audio": False}
    result = await submit_happywan("happywan/video", wire, local_task_id="task-route")
    assert result["error"] == "network_error"
    assert await service.find_operation("task-route")
    kie.assert_not_awaited()


@pytest.mark.asyncio
async def test_redirect_disabled_and_credentials_never_sent_to_other_origin(native, monkeypatch):
    service, _ = native
    from unittest.mock import MagicMock
    session = MagicMock()
    response = MagicMock(status=302, headers={"Location": "https://evil.example/steal"})
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=response)
    context.__aexit__ = AsyncMock(return_value=False)
    session.request.return_value = context
    outer = MagicMock()
    outer.__aenter__ = AsyncMock(return_value=session)
    outer.__aexit__ = AsyncMock(return_value=False)
    factory = MagicMock(return_value=outer)
    monkeypatch.setattr(service.aiohttp, "ClientSession", factory)
    with pytest.raises(service.APIError):
        await service._request_json("GET", "https://evil.example", "/v1/models")
    factory.assert_not_called()
    with pytest.raises(service.APIError) as error:
        await service._request_json("POST", service._origin(), "/v1/videos/generations", key="test-key", body=b"{}")
    assert error.value.status == 302
    args = session.request.call_args
    assert args.kwargs["allow_redirects"] is False
    assert args.kwargs["headers"]["X-Client-Request-Id"] == "test-key"
    assert args.kwargs["headers"]["Authorization"] == "Bearer synthetic-only"


@pytest.mark.asyncio
async def test_concurrent_advances_only_one_post(native, monkeypatch):
    import asyncio
    service, _ = native
    operation = await service.register("test-race", {"model": "happywan"})
    entered = asyncio.Event()
    release = asyncio.Event()

    async def request(*args, **kwargs):
        entered.set()
        await release.wait()
        return 202, {"request_id": "race-1"}

    mock = AsyncMock(side_effect=request)
    monkeypatch.setattr(service, "_request_json", mock)
    first = asyncio.create_task(service.advance(operation))
    await asyncio.wait_for(entered.wait(), 2)
    assert await service.advance(operation) == "uncertain"
    release.set()
    assert await first == "accepted"
    mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_content_is_authenticated_bounded_and_atomic(native, monkeypatch, tmp_path):
    from unittest.mock import MagicMock
    service, _ = native
    operation = await service.register("test-content", {"model": "happywan"})
    monkeypatch.setattr(service, "_request_json", AsyncMock(return_value=(202, {"request_id": "content-1"})))
    assert await service.advance(operation) == "accepted"
    data = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 12

    async def chunks(size):
        yield data[:5]
        yield data[5:]

    response = MagicMock(status=200, content_length=len(data), headers={})
    response.content.iter_chunked.side_effect = chunks
    session = MagicMock()
    session.get.return_value.__aenter__ = AsyncMock(return_value=response)
    session.get.return_value.__aexit__ = AsyncMock(return_value=False)
    outer = MagicMock()
    outer.__aenter__ = AsyncMock(return_value=session)
    outer.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(service.aiohttp, "ClientSession", MagicMock(return_value=outer))
    destination = tmp_path / "result.mp4"
    assert await service.download_content(operation, destination, maximum=100) == str(destination)
    assert destination.read_bytes() == data
    assert session.get.call_args.args[0].endswith("/v1/videos/content-1/content")
    assert session.get.call_args.kwargs["allow_redirects"] is False
    assert session.get.call_args.kwargs["headers"]["Authorization"] == "Bearer synthetic-only"
    with pytest.raises(ValueError, match="too large"):
        await service.download_content(operation, destination, maximum=10)
    assert destination.read_bytes() == data
    assert not list(tmp_path.glob(".happywan-*"))


@pytest.mark.asyncio
async def test_withdrawn_reference_never_replayed(native, monkeypatch):
    service, clock = native
    from bot.services import happywan_repeat_choices
    permission = AsyncMock(side_effect=[True, False])
    monkeypatch.setattr(happywan_repeat_choices, "all_choices_still_published", permission)
    operation = await service.register("test-withdraw", {"model": "happywan"}, choices={(5, "a" * 32)})
    mock = AsyncMock(side_effect=[TimeoutError(), service.APIError(404)])
    monkeypatch.setattr(service, "_request_json", mock)
    assert await service.advance(operation) == "uncertain"
    clock[0] += 12
    assert await service.advance(operation) == "uncertain"
    assert [c.args[0] for c in mock.await_args_list] == ["POST", "GET"]
    assert permission.await_args.args[0] == {(5, "a" * 32)}


@pytest.mark.asyncio
async def test_native_shared_lifecycle_reservation_and_receipt_recovery(native, monkeypatch):
    from bot import database
    from bot.services.preset_manager import preset_manager
    from bot.services.wan3_prime_lifecycle import Wan3PrimeActor, Wan3PrimeLifecycle

    service, clock = native
    config = preset_manager.get_price_config()
    config.setdefault("costs_reference", {}).setdefault("video_models", {})["happywan"] = {
        "public_enabled": True, "billing_rates": {
            "480P": {"output": "1.5"}, "720P": {"output": "2.5"}, "1080P": {"output": "4"},
        },
    }
    monkeypatch.setattr(preset_manager, "get_price_config", lambda: config)
    monkeypatch.setattr(service, "available", AsyncMock(return_value=True))
    user = await database.get_or_create_user(123457)
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        await db.execute("UPDATE users SET credits=100 WHERE id=?", (user.id,))
        await db.commit()
    actor = Wan3PrimeActor(user_id=user.id, telegram_id=123457)
    lifecycle = Wan3PrimeLifecycle()
    request = {"model": "happywan", "scenario": "text", "prompt": "Cup on table",
               "duration": 5, "resolution": "720P", "aspect_ratio": "9:16", "audio": False}
    quote = await lifecycle.quote(actor, request)
    assert quote.reserve_credits == 12.5
    mock = AsyncMock(side_effect=TimeoutError())
    monkeypatch.setattr(service, "_request_json", mock)
    launched = await lifecycle.launch(actor, request, quote, "native-shared-fixture")
    task = launched["task_id"]
    operation = service.native_id(task)
    key = operation.removeprefix(service.PREFIX)
    assert launched["status"] == "unknown"
    assert await service.find_operation(task) == operation
    duplicate = await lifecycle.launch(actor, request, quote, "native-shared-fixture")
    assert duplicate["task_id"] == task
    mock.assert_awaited_once()
    clock[0] += 60
    mock.side_effect = [(200, {"id": "shared-video", "client_request_id": key, "model_slug": "happywan"})]
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        await db.execute("UPDATE wan3_prime_intents SET lease_until=NULL,next_attempt_at=NULL WHERE internal_task_id=?", (task,))
        await db.commit()
    await lifecycle._recover_native_happywan(limit=10)
    assert await service.receipt_for(operation) == ("shared-video", "happywan")
    assert (await lifecycle.status(actor, task))["provider_task_id"] == operation
    mock.side_effect = [(200, {"request_id": "shared-video", "client_request_id": key, "status": "failed"})]
    await lifecycle.reconcile_once(provider_task_id=operation)
    assert (await lifecycle.status(actor, task))["status"] == "failed"
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        balance = await (await db.execute("SELECT credits FROM users WHERE id=?", (user.id,))).fetchone()
    assert balance[0] == 100


@pytest.mark.asyncio
async def test_worker_retries_native_503_while_result_polling_is_blocked(native, monkeypatch):
    import asyncio

    from bot import database
    from bot.services.preset_manager import preset_manager
    from bot.services.wan3_prime_lifecycle import Wan3PrimeActor, Wan3PrimeLifecycle

    service, clock = native
    config = preset_manager.get_price_config()
    config.setdefault("costs_reference", {}).setdefault("video_models", {})["happywan"] = {
        "public_enabled": True, "billing_rates": {
            "480P": {"output": "1.5"}, "720P": {"output": "2.5"}, "1080P": {"output": "4"},
        },
    }
    monkeypatch.setattr(preset_manager, "get_price_config", lambda: config)
    monkeypatch.setattr(service, "available", AsyncMock(return_value=True))
    user = await database.get_or_create_user(123457)
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        await db.execute("UPDATE users SET credits=100 WHERE id=?", (user.id,))
        await db.commit()
    actor = Wan3PrimeActor(user_id=user.id, telegram_id=123457)
    lifecycle = Wan3PrimeLifecycle()
    request = {"model": "happywan", "scenario": "text", "prompt": "Cup on table",
               "duration": 5, "resolution": "720P", "aspect_ratio": "9:16", "audio": False}
    quote = await lifecycle.quote(actor, request)
    accepted = asyncio.Event()
    parked = asyncio.Event()
    bind = lifecycle._bind_provider_id

    async def observe_bind(task_id, operation_id):
        await bind(task_id, operation_id)
        accepted.set()

    async def blocked_result_polling():
        await parked.wait()

    monkeypatch.setattr(lifecycle, "_bind_provider_id", observe_bind)
    monkeypatch.setattr(lifecycle, "reconcile_once", blocked_result_polling)
    upstream = AsyncMock(side_effect=service.APIError(503, 60))
    monkeypatch.setattr(service, "_request_json", upstream)
    launched = await lifecycle.launch(actor, request, quote, "worker-retry-503")
    task = launched["task_id"]
    assert launched["status"] == "unknown"
    key = service.native_id(task).removeprefix(service.PREFIX)
    clock[0] += 59
    await lifecycle._recover_native_happywan(limit=10)
    upstream.assert_awaited_once()
    clock[0] += 1
    upstream.side_effect = [
        service.APIError(404),
        (202, {"request_id": "video-recovered-503", "client_request_id": key}),
    ]
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        await db.execute("UPDATE wan3_prime_intents SET lease_until=NULL,next_attempt_at=NULL WHERE internal_task_id=?", (task,))
        await db.commit()
    await lifecycle.start_worker()
    try:
        await asyncio.wait_for(accepted.wait(), timeout=5)
        first, lookup, second = upstream.await_args_list
        assert lookup.args[0] == "GET"
        assert lookup.args[2].endswith(key)
        assert first.args == second.args
        assert first.kwargs == second.kwargs
        assert first.kwargs["key"] == key
        async with database.db_backend.connect(database.DATABASE_PATH) as db:
            balance = await (await db.execute("SELECT credits FROM users WHERE id=?", (user.id,))).fetchone()
        assert balance[0] == 100 - quote.reserve_credits
        assert (await lifecycle.status(actor, task))["status"] == "submitted"
    finally:
        await lifecycle.cleanup()


@pytest.mark.asyncio
async def test_native_reference_uses_https_without_kie_upload(native, monkeypatch):
    service, _ = native
    from bot.services.happywan_transport import submit_happywan
    from bot.services.kie_file_upload_service import kie_file_upload_service
    upload = AsyncMock()
    monkeypatch.setattr(kie_file_upload_service, "upload_local_image_source", upload)
    monkeypatch.setattr(service, "available", AsyncMock(return_value=True))
    mock = AsyncMock(return_value=(202, {"request_id": "ref-1"}))
    monkeypatch.setattr(service, "_request_json", mock)
    image = "https://neuromixbot.com/uploads/refs/image/1/example.jpg"
    wire = {"prompt": "Image1 and Video1", "reference_task_type": "reference",
            "duration": 15, "resolution": "720P", "aspect_ratio": "9:16", "audio": True,
            "reference_image_urls": [image],
            "reference_video_urls": ["https://example.test/video.mp4"],
            "reference_audio_urls": ["https://example.test/audio.mp3"]}
    result = await submit_happywan("happywan/video", wire, local_task_id="task-reference")
    assert result["success"]
    upload.assert_not_awaited()
    import json
    body = json.loads(mock.await_args.kwargs["body"])
    assert body["reference_images"] == [{"url": image}]
    assert body["reference_videos"] == [{"url": "https://example.test/video.mp4"}]
    assert body["reference_audios"] == [{"url": "https://example.test/audio.mp3"}]
    assert body["prompt"] == "@Image 1 and @Video 1"


@pytest.mark.asyncio
async def test_recovery_worker_reads_postgres_mapping_values(monkeypatch):
    from contextlib import asynccontextmanager

    from bot import db as db_backend
    from bot.postgres_aiosqlite import PostgresRow
    from bot.services import happywan_neironych as service
    from bot.services.wan3_prime_lifecycle import Wan3PrimeLifecycle

    task = "synthetic-recovery"
    operation = service.native_id(task)
    row = PostgresRow(["internal_task_id", "operation_id"], (task, operation))
    cursor = AsyncMock()
    cursor.fetchall.return_value = [row]
    db = AsyncMock()
    db.execute.return_value = cursor

    @asynccontextmanager
    async def connect(*args, **kwargs):
        yield db

    lifecycle = Wan3PrimeLifecycle()
    monkeypatch.setattr(db_backend, "connect", connect)
    claim = AsyncMock(side_effect=lambda task_id, **kwargs: task_id == task)
    advance = AsyncMock(return_value="accepted")
    bind = AsyncMock()
    checked = AsyncMock()
    monkeypatch.setattr(lifecycle, "_claim_reconcile_lease", claim)
    monkeypatch.setattr(service, "advance", advance)
    monkeypatch.setattr(lifecycle, "_bind_provider_id", bind)
    monkeypatch.setattr(lifecycle, "_mark_checked", checked)
    await lifecycle._recover_native_happywan(limit=10)
    claim.assert_awaited_once_with(task, respect_backoff=True)
    advance.assert_awaited_once_with(operation)
    bind.assert_awaited_once_with(task, operation)
    checked.assert_awaited_once_with(task, retry_seconds=12)


@pytest.mark.asyncio
async def test_ready_content_retries_only_interrupted_range(native, monkeypatch, tmp_path):
    """A stalled response must not restart generation or the entire file."""
    from unittest.mock import MagicMock
    service, _ = native
    operation = await service.register("test-range-retry", {"model": "happywan"})
    submit = AsyncMock(return_value=(202, {"request_id": "range-content"}))
    monkeypatch.setattr(service, "_request_json", submit)
    assert await service.advance(operation) == "accepted"
    payload = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 20
    monkeypatch.setattr(service, "CONTENT_RANGE_BYTES", 16, raising=False)

    def range_response(start, end, fail=False):
        async def chunks(_):
            yield payload[start:start+4]
            if fail:
                raise TimeoutError()
            yield payload[start+4:end+1]

        response = MagicMock(status=206, content_length=end-start+1,
                             headers={"Content-Range": f"bytes {start}-{end}/{len(payload)}"})
        response.content.iter_chunked.side_effect = chunks
        ctx = MagicMock()
        ctx.__aenter__ = AsyncMock(return_value=response)
        ctx.__aexit__ = AsyncMock(return_value=False)
        return ctx

    session = MagicMock()
    session.get.side_effect = [
        range_response(0, 15),
        range_response(16, 31, fail=True),
        range_response(16, 31),
    ]
    outer = MagicMock()
    outer.__aenter__ = AsyncMock(return_value=session)
    outer.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(service.aiohttp, "ClientSession", MagicMock(return_value=outer))
    destination = tmp_path / "result.mp4"
    assert await service.download_content(operation, destination, maximum=100) == str(destination)
    assert destination.read_bytes() == payload
    assert [c.kwargs["headers"]["Range"] for c in session.get.call_args_list] == [
        "bytes=0-15", "bytes=16-31", "bytes=16-31"
    ]
    assert all(c.kwargs["allow_redirects"] is False for c in session.get.call_args_list)
    assert all(c.args[0].endswith("/v1/videos/range-content/content") for c in session.get.call_args_list)
    submit.assert_awaited_once()
    assert not list(tmp_path.glob(".happywan-*"))


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_response, expected_exception", [
    ("wrong_start", "APIError"),
    ("changed_length", "APIError"),
    ("changed_etag", "APIError"),
    ("full_after_partial", "APIError"),
    ("oversized_total", "ValueError"),
    ("truncated", "ClientPayloadError"),
    ("unavailable", "APIError"),
])
async def test_range_failure_never_publishes_partial_file(native, monkeypatch, tmp_path,
                                                          bad_response, expected_exception):
    from unittest.mock import MagicMock
    service, _ = native
    operation = await service.register("test-range-bad", {"model": "happywan"})
    submit = AsyncMock(return_value=(202, {"request_id": "range-content"}))
    monkeypatch.setattr(service, "_request_json", submit)
    assert await service.advance(operation) == "accepted"
    monkeypatch.setattr(service, "CONTENT_RANGE_BYTES", 16)
    monkeypatch.setattr(service.asyncio, "sleep", AsyncMock())
    payload = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 20

    def ctx(status, content_range, data, length=16, etag='"v1"'):
        async def chunks(_):
            yield data
        headers = {"Content-Range": content_range, "ETag": etag}
        response = MagicMock(status=status, headers=headers, content_length=length)
        response.content.iter_chunked.side_effect = chunks
        result = MagicMock()
        result.__aenter__ = AsyncMock(return_value=response)
        result.__aexit__ = AsyncMock(return_value=False)
        return result

    first = ctx(206, "bytes 0-15/32", payload[:16])
    bad = {
        "wrong_start": lambda: ctx(206, "bytes 0-15/32", payload[:16]),
        "changed_length": lambda: ctx(206, "bytes 16-31/48", payload[16:]),
        "changed_etag": lambda: ctx(206, "bytes 16-31/32", payload[16:], etag='"v2"'),
        "full_after_partial": lambda: ctx(200, "", payload, length=32),
        "oversized_total": lambda: ctx(206, "bytes 16-31/101", payload[16:]),
        "truncated": lambda: ctx(206, "bytes 16-31/32", payload[16:20]),
        "unavailable": lambda: ctx(503, "", b""),
    }[bad_response]
    session = MagicMock()
    session.get.side_effect = [first, bad(), bad(), bad()]
    outer = MagicMock()
    outer.__aenter__ = AsyncMock(return_value=session)
    outer.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(service.aiohttp, "ClientSession", MagicMock(return_value=outer))
    destination = tmp_path / "result.mp4"
    destination.write_bytes(b"existing")
    expected = {"APIError": service.APIError, "ValueError": ValueError,
                "ClientPayloadError": service.aiohttp.ClientPayloadError}[expected_exception]
    with pytest.raises(expected):
        await service.download_content(operation, destination, maximum=100)
    assert destination.read_bytes() == b"existing"
    assert not list(tmp_path.glob(".happywan-*"))
    assert session.get.call_args_list[1].kwargs["headers"]["If-Range"] == '"v1"'
    submit.assert_awaited_once()


@pytest.mark.asyncio
async def test_content_total_deadline_removes_partial_file(native, monkeypatch, tmp_path):
    import asyncio
    from unittest.mock import MagicMock
    service, _ = native
    operation = await service.register("test-range-total-deadline", {"model": "happywan"})
    submit = AsyncMock(return_value=(202, {"request_id": "range-content"}))
    monkeypatch.setattr(service, "_request_json", submit)
    assert await service.advance(operation) == "accepted"

    async def stalled(_):
        yield b"\x00\x00\x00\x18ftypmp42"
        await asyncio.sleep(10)

    response = MagicMock(status=206, content_length=32,
                         headers={"Content-Range": "bytes 0-31/32"})
    response.content.iter_chunked.side_effect = stalled
    session = MagicMock()
    session.get.return_value.__aenter__ = AsyncMock(return_value=response)
    session.get.return_value.__aexit__ = AsyncMock(return_value=False)
    outer = MagicMock()
    outer.__aenter__ = AsyncMock(return_value=session)
    outer.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(service.aiohttp, "ClientSession", MagicMock(return_value=outer))
    destination = tmp_path / "result.mp4"
    with pytest.raises(TimeoutError):
        await service.download_content(operation, destination, maximum=100, max_elapsed=0.05)
    assert not destination.exists()
    assert not list(tmp_path.glob(".happywan-*"))
    assert session.get.call_count == 1
    submit.assert_awaited_once()


@pytest.mark.asyncio
async def test_receipt_lookup_503_does_not_consume_paid_post_retry_budget(native, monkeypatch):
    service, clock = native
    monkeypatch.setenv("NEIRONYCH_HAPPYWAN_SUBMIT_ATTEMPTS", "2")
    operation = await service.register("receipt-503-budget", {"model": "happywan", "prompt": "test"})
    mock = AsyncMock(side_effect=[
        service.APIError(503), service.APIError(503), service.APIError(503),
        service.APIError(404), (202, {"request_id": "retried-after-lookup-outage"}),
    ])
    monkeypatch.setattr(service, "_request_json", mock)
    assert await service.advance(operation) == "uncertain"
    assert (await service._record(operation))["attempts"] == 1
    for _ in range(2):
        clock[0] += 360
        assert await service.advance(operation) == "uncertain"
        assert (await service._record(operation))["attempts"] == 1
    clock[0] += 360
    assert await service.advance(operation) == "accepted"
    posts = [call for call in mock.await_args_list if call.args[0] == "POST"]
    assert len(posts) == 2
    assert posts[0].kwargs == posts[1].kwargs
    assert (await service._record(operation))["attempts"] == 2


@pytest.mark.asyncio
async def test_expired_lookup_lease_cannot_post_after_other_worker_recovers(native, monkeypatch):
    import asyncio

    service, clock = native
    monkeypatch.setenv("NEIRONYCH_HAPPYWAN_SUBMIT_ATTEMPTS", "3")
    operation = await service.register("receipt-lease-race", {"model": "happywan"})
    entered = asyncio.Event()
    release = asyncio.Event()
    get_count = 0
    post_count = 0

    async def request(method, *args, **kwargs):
        nonlocal get_count, post_count
        if method == "POST":
            post_count += 1
            if post_count == 1:
                raise service.APIError(503)
            if post_count == 2:
                return 202, {"request_id": "recovered-by-second-worker"}
            raise AssertionError("expired lookup lease must not submit another POST")
        get_count += 1
        if get_count == 1:
            entered.set()
            await release.wait()
        raise service.APIError(404)

    monkeypatch.setattr(service, "_request_json", AsyncMock(side_effect=request))
    assert await service.advance(operation) == "uncertain"
    clock[0] += 360
    first = asyncio.create_task(service.advance(operation))
    await asyncio.wait_for(entered.wait(), 2)
    clock[0] += 360  # the first reconciliation lease is now stale
    try:
        assert await service.advance(operation) == "accepted"
    finally:
        release.set()
        await first
    assert post_count == 2
    assert await service.receipt_for(operation) == ("recovered-by-second-worker", "happywan")
