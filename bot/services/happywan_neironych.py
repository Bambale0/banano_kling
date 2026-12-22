"""Native HappyWan transport. Durable operation identity is separate from the API receipt.

The existing wallet/lifecycle owns reservation and settlement; this adapter owns
only the frozen provider request, bounded retry and authenticated media transport.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import tempfile
import time
import uuid
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp

from bot import db as db_backend
from bot.services.wan3_prime_schema import execute_wan_ddl

logger = logging.getLogger(__name__)
PREFIX = "hwn:"
DEFAULT_ORIGIN = "https://api.xn--e1aikcel5c5a.online"
LEGACY_MODEL = "happywan/video"
RECEIPT = re.compile(r"[A-Za-z0-9_-]{1,160}\Z")
FIELDS = (("reference_image_urls", "reference_images", 50),
          ("reference_video_urls", "reference_videos", 10),
          ("reference_audio_urls", "reference_audios", 10))


def native_id(local_task_id):
    return PREFIX + str(uuid.uuid5(uuid.NAMESPACE_URL, "neuromix:happywan:" + local_task_id))


def is_native_id(value):
    if not isinstance(value, str) or not value.startswith(PREFIX):
        return False
    try:
        return value == PREFIX + str(uuid.UUID(value[len(PREFIX):]))
    except ValueError:
        return False


def _int_setting(name, default, low, high):
    value = int(os.getenv(name, str(default)))
    if not low <= value <= high:
        raise ValueError(f"Invalid {name}")
    return value


def _origin():
    value = os.getenv("NEIRONYCH_API_BASE_URL", DEFAULT_ORIGIN).rstrip("/")
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.path or parsed.query or parsed.fragment or parsed.port not in (None, 443)):
        raise ValueError("Invalid Neironych HTTPS origin")
    return value


def configured_model():
    return os.getenv("NEIRONYCH_HAPPYWAN_MODEL_ID", "happywan").strip()


def enabled():
    return (os.getenv("HAPPYWAN_NEIRONYCH_ENABLED", "1").lower() not in {"0", "false", "no", "off"}
            and bool(os.getenv("NEIRONYCH_API_KEY", "").strip()))


def _media_url(value):
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("HappyWan native requires HTTPS media")
    return value


def compile_payload(wire, model):
    """Return None only for a legacy mode without a verified native equivalent."""
    mode = wire.get("reference_task_type")
    if (mode not in {"auto", "reference", "edit"} or wire.get("first_frame_url")
            or wire.get("last_frame_url") or wire.get("output_format", "mp4") != "mp4"
            or wire.get("return_last_frame") or (mode != "edit" and wire.get("duration") == -1)):
        return None
    if not model or not RECEIPT.fullmatch(model):
        raise ValueError("Invalid native model ID")
    quality = str(wire.get("resolution", "")).lower()
    if quality not in {"480p", "720p", "1080p"} or type(wire.get("audio")) is not bool:
        raise ValueError("Invalid HappyWan native output settings")
    prompt = wire.get("prompt")
    if not isinstance(prompt, str):
        raise TypeError("Invalid HappyWan native prompt")
    # Existing KIE numbered references use Image1/Video1; the native API
    # documents @Image 1/@Video 1. Do not rewrite ordinary text.
    prompt = re.sub(r"(?<![\w@])@?(Image|Video|Audio)\s*(\d+)\b",
                    lambda m: "@" + m[1].capitalize() + " " + m[2], prompt, flags=re.IGNORECASE)
    body = {"model": model, "prompt": prompt, "resolution": quality, "generate_audio": wire["audio"]}
    if mode == "edit":
        body["omni_reference_task_type"] = "edit"
    else:
        duration = wire.get("duration")
        ratio = wire.get("aspect_ratio")
        if type(duration) is not int or not 2 <= duration <= 45:
            raise ValueError("Invalid HappyWan native duration")
        if ratio not in {"adaptive", "21:9", "16:9", "4:3", "1:1", "3:4", "9:16"}:
            raise ValueError("Invalid HappyWan native ratio")
        body.update(duration=duration, aspect_ratio=ratio)
    for old, new, maximum in FIELDS:
        refs = wire.get(old, [])
        if not isinstance(refs, list) or len(refs) > maximum:
            raise ValueError("Invalid HappyWan native references")
        if refs:
            body[new] = [{"url": _media_url(url)} for url in refs]
    if mode == "edit" and len(body.get("reference_videos", [])) != 1:
        raise ValueError("HappyWan edit requires source video")
    return body


def _retry_after(value):
    if not value:
        return 0
    try:
        return max(0, int(value))
    except ValueError:
        try:
            return max(0, int((parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()) + 1)
        except (ValueError, TypeError, OverflowError):
            return 0


class APIError(RuntimeError):
    def __init__(self, status=None, retry_after=0):
        super().__init__(f"HappyWan HTTP {status}" if status is not None else "HappyWan acknowledgement unavailable")
        self.status = status
        self.retry_after = retry_after


def _headers(key=None):
    token = os.getenv("NEIRONYCH_API_KEY", "").strip()
    if not token:
        raise APIError()
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    if key is not None:
        headers.update({"Content-Type": "application/json", "Idempotency-Key": key, "X-Client-Request-Id": key})
    return headers


async def _request_json(method, origin, path, *, key=None, body=None):
    if origin != _origin():
        raise APIError()
    timeout = aiohttp.ClientTimeout(total=_int_setting("NEIRONYCH_HAPPYWAN_HTTP_TIMEOUT_SECONDS", 25, 5, 120))
    async with (
        aiohttp.ClientSession(timeout=timeout, trust_env=False) as session,
        session.request(method, origin + path, headers=_headers(key), data=body, allow_redirects=False) as response,
    ):
        if response.status not in {200, 202}:
            raise APIError(response.status, _retry_after(response.headers.get("Retry-After")))
        try:
            data = await response.json(content_type=None)
        except (ValueError, TypeError) as exc:
            raise APIError(response.status) from exc
        if not isinstance(data, dict):
            raise APIError(response.status)
        return response.status, data


async def available(model):
    try:
        _, data = await _request_json("GET", _origin(), "/v1/models")
        return any(isinstance(item, dict) and item.get("id") == model for item in data.get("data", []))
    except (APIError, aiohttp.ClientError, TimeoutError, ValueError, TypeError):
        logger.warning("happywan_native_catalog_unavailable")
        return False


async def init_schema():
    async with db_backend.connect() as db:
        await execute_wan_ddl(db, """CREATE TABLE IF NOT EXISTS happywan_native_operations (
            operation_id TEXT PRIMARY KEY, local_task_id TEXT UNIQUE NOT NULL,
            origin TEXT NOT NULL, payload TEXT NOT NULL, choices TEXT NOT NULL, request_id TEXT UNIQUE,
            state TEXT NOT NULL DEFAULT 'ready', attempts INTEGER NOT NULL DEFAULT 0,
            next_attempt_epoch BIGINT NOT NULL DEFAULT 0, last_http INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")
        await db.commit()


async def _record(operation_id):
    async with db_backend.connect() as db:
        db.row_factory = db_backend.Row
        row = await (await db.execute("SELECT * FROM happywan_native_operations WHERE operation_id=?",
                                       (operation_id,))).fetchone()
        return dict(row) if row else None


async def register(local_task_id, payload, *, choices=(), fence=None):
    """Persist the exact outgoing JSON and key before any paid request."""
    await init_schema()
    operation = native_id(local_task_id)
    frozen = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    origin = _origin()
    frozen_choices = json.dumps(sorted(choices), separators=(",", ":"))
    async with db_backend.connect() as db:
        if fence is not None:
            scope, lease = fence
            if scope == "wan":
                locked = await db.execute("""UPDATE wan3_prime_intents SET lease_until=lease_until
                    WHERE internal_task_id=? AND status='submitting' AND settled=0
                    AND lease_until=? AND lease_until>CURRENT_TIMESTAMP""", (local_task_id, lease))
            elif scope == "web":
                locked = await db.execute("""UPDATE web_generation_tasks SET lease_until_epoch=lease_until_epoch
                    WHERE task_id=? AND status='pending' AND phase='submitting'
                    AND lease_until_epoch=? AND lease_until_epoch>?""", (local_task_id, lease, _now()))
            else:
                raise ValueError("Invalid HappyWan submission scope")
            if locked.rowcount != 1:
                await db.rollback()
                raise RuntimeError("HappyWan submission lease expired")
        await db.execute("""INSERT INTO happywan_native_operations(operation_id,local_task_id,origin,payload,choices)
            VALUES (?,?,?,?,?) ON CONFLICT(operation_id) DO NOTHING""", (operation, local_task_id, origin, frozen, frozen_choices))
        await db.commit()
    row = await _record(operation)
    if not row or row["payload"] != frozen or row["origin"] != origin or row["choices"] != frozen_choices:
        raise RuntimeError("HappyWan native intent mismatch")
    return operation


async def find_operation(local_task_id):
    await init_schema()
    row = await _record(native_id(local_task_id))
    return row["operation_id"] if row else None


def _now():
    return int(time.time())


async def _claim(operation, row):
    now = _now()
    lease = now + 2 * _int_setting("NEIRONYCH_HAPPYWAN_HTTP_TIMEOUT_SECONDS", 25, 5, 120) + 10
    async with db_backend.connect() as db:
        changed = await db.execute("""UPDATE happywan_native_operations SET
            state='uncertain',next_attempt_epoch=?,updated_at=CURRENT_TIMESTAMP
            WHERE operation_id=? AND request_id IS NULL AND state IN ('ready','uncertain')
            AND attempts=? AND next_attempt_epoch<=?""",
            (lease, operation, row["attempts"], now))
        await db.commit()
        return lease if changed.rowcount == 1 else None


async def _begin_post(operation, attempt, lease):
    """Consume a paid attempt only when the worker still owns its claim."""
    async with db_backend.connect() as db:
        changed = await db.execute("""UPDATE happywan_native_operations SET attempts=attempts+1,
            updated_at=CURRENT_TIMESTAMP WHERE operation_id=? AND attempts=?
            AND request_id IS NULL AND state='uncertain'
            AND next_attempt_epoch=? AND next_attempt_epoch>?""",
            (operation, attempt, lease, _now()))
        await db.commit()
        return changed.rowcount == 1


async def _save_attempt(operation, attempt, lease, *, receipt=None, state="uncertain", status=None, delay=0):
    async with db_backend.connect() as db:
        changed = await db.execute("""UPDATE happywan_native_operations SET request_id=COALESCE(?,request_id),
            state=?,last_http=?,next_attempt_epoch=?,updated_at=CURRENT_TIMESTAMP
            WHERE operation_id=? AND attempts=? AND request_id IS NULL AND next_attempt_epoch=?""",
            (receipt, state, status, _now() + delay, operation, attempt, lease))
        await db.commit()
        return changed.rowcount == 1


async def _lookup_receipt(row, key):
    """The documented partner-scoped lookup uses the original client UUID."""
    try:
        _, record = await _request_json("GET", row["origin"], f"/api/v1/generations/by-client-request-id/{key}")
    except APIError as exc:
        if exc.status == 404:
            return None
        raise
    receipt = record.get("id")
    if (record.get("client_request_id") != key
            or record.get("model_slug") != json.loads(row["payload"])["model"]
            or not isinstance(receipt, str) or not RECEIPT.fullmatch(receipt)):
        raise APIError()
    return receipt


async def advance(operation):
    """Never send a different body/key or replace an ambiguous native operation."""
    row = await _record(operation)
    if not row:
        return "uncertain"
    if row["request_id"]:
        return "accepted"
    if row["state"] == "rejected":
        return "rejected"
    maximum = _int_setting("NEIRONYCH_HAPPYWAN_SUBMIT_ATTEMPTS", 3, 1, 8)
    can_post = row["attempts"] < maximum
    lease = await _claim(operation, row)
    if lease is None:
        return "uncertain"
    attempt = row["attempts"]
    key = operation[len(PREFIX):]
    posting = False
    try:
        if attempt:
            receipt = await _lookup_receipt(row, key)
            if receipt:
                saved = await _save_attempt(operation, attempt, lease, receipt=receipt, state="accepted", status=200)
                if saved:
                    logger.info("happywan_native_recovered operation=%s request_id=%s", operation, receipt)
                    return "accepted"
                return "uncertain"
        if not can_post:
            await _save_attempt(operation, attempt, lease, delay=300)
            logger.warning("happywan_native_receipt_unconfirmed operation=%s attempts=%s", operation, attempt)
            return "uncertain"
        from bot.services.happywan_repeat_choices import all_choices_still_published
        if not await all_choices_still_published({tuple(choice) for choice in json.loads(row["choices"])}):
            state = "rejected" if attempt == 0 else "uncertain"
            saved = await _save_attempt(operation, attempt, lease, state=state, delay=300)
            return state if saved else "uncertain"
        # GET errors and permission checks are not paid attempts. Recheck the
        # exact lease just before POST: a slow lookup may have been superseded.
        if not await _begin_post(operation, attempt, lease):
            return "uncertain"
        attempt += 1
        posting = True
        status, response = await _request_json("POST", row["origin"], "/v1/videos/generations",
                                               key=key, body=row["payload"].encode("utf-8"))
        receipt = response.get("request_id")
        if (status != 202 or not isinstance(receipt, str) or not RECEIPT.fullmatch(receipt)
                or response.get("client_request_id", key) != key):
            raise APIError(status)
        saved = await _save_attempt(operation, attempt, lease, receipt=receipt, state="accepted", status=status)
        if saved:
            logger.info("happywan_native_accepted operation=%s request_id=%s", operation, receipt)
            return "accepted"
        return "uncertain"
    except (APIError, aiohttp.ClientError, TimeoutError) as exc:
        status = exc.status if isinstance(exc, APIError) else None
        definite = posting and attempt == 1 and status in {400, 401, 402, 403, 404, 422}
        delay = max(2 ** max(1, attempt) if can_post else 300, exc.retry_after if isinstance(exc, APIError) else 0)
        saved = await _save_attempt(operation, attempt, lease, state="rejected" if definite else "uncertain",
                                    status=status, delay=delay)
        logger.warning("happywan_native_submit operation=%s attempt=%s http=%s definite=%s", operation, attempt, status, definite)
        return "rejected" if definite and saved else "uncertain"


async def submission_result(operation):
    state = await advance(operation)
    if state == "accepted":
        return {"success": True, "task_id": operation, "provider": "neironych"}
    if state == "rejected":
        return {"success": False, "error": "api_error", "message": "Neironych rejected HappyWan request"}
    return {"success": False, "error": "network_error", "message": "Neironych acceptance unconfirmed"}


async def receipt_for(operation):
    row = await _record(operation)
    return (row["request_id"], json.loads(row["payload"])["model"]) if row and row["request_id"] else None


async def get_task_status(operation):
    row = await _record(operation)
    if not row or not row["request_id"]:
        return None
    if row["next_attempt_epoch"] > _now():
        return None
    receipt = row["request_id"]
    try:
        _, record = await _request_json("GET", row["origin"], f"/v1/videos/{receipt}")
    except (APIError, aiohttp.ClientError, TimeoutError) as exc:
        delay = max(12, exc.retry_after if isinstance(exc, APIError) else 0)
        async with db_backend.connect() as db:
            await db.execute("UPDATE happywan_native_operations SET next_attempt_epoch=?,last_http=? WHERE operation_id=?",
                             (_now() + delay, exc.status if isinstance(exc, APIError) else None, operation))
            await db.commit()
        return None
    if (record.get("request_id") != receipt or record.get("client_request_id") != operation[len(PREFIX):]
            or record.get("model", json.loads(row["payload"])["model"]) != json.loads(row["payload"])["model"]):
        logger.warning("happywan_native_status_binding_mismatch operation=%s", operation)
        return None
    state = str(record.get("status") or "").lower()
    if state in {"failed", "expired"}:
        return {"taskId": operation, "model": LEGACY_MODEL, "state": "failed", "failCode": "neironych_" + state}
    if state == "done":
        return {"taskId": operation, "model": LEGACY_MODEL, "state": "success", "response": {"resultUrls": [operation]}}
    return {"taskId": operation, "model": LEGACY_MODEL, "state": "pending"}


# The authenticated content endpoint identifies an immutable completed generation.
# Its documented 206 responses allow bounded retries of a single interrupted range.
CONTENT_RANGE_BYTES = 4 * 1024 * 1024
_CONTENT_RANGE = re.compile(r"bytes (\d+)-(\d+)/(\d+)\Z")


async def _read_content_range(session, url, handle, *, start, total, maximum, validator):
    end = min(start + CONTENT_RANGE_BYTES - 1, maximum - 1)
    if total is not None:
        end = min(end, total - 1)
    headers = {**_headers(), "Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"}
    if validator:
        headers["If-Range"] = validator
    async with session.get(url, headers=headers, allow_redirects=False) as response:
        if response.status not in {200, 206}:
            raise APIError(response.status, _retry_after(response.headers.get("Retry-After")))
        if response.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise APIError(response.status)
        if response.status == 206:
            match = _CONTENT_RANGE.fullmatch(response.headers.get("Content-Range", ""))
            if not match:
                raise APIError(206)
            first, last, length = map(int, match.groups())
            if length > maximum:
                raise ValueError("HappyWan content too large")
            if (first != start or last != min(end, length - 1) or last < first
                    or (total is not None and total != length)):
                raise APIError(206)
            expected = last - first + 1
            if response.content_length is not None and response.content_length != expected:
                raise APIError(206)
            etag = response.headers.get("ETag")
            if validator and etag != validator:
                raise APIError(206)
            if etag and not etag.startswith("W/"):
                validator = etag
        elif start == 0 and total is None:
            # Backward compatibility: a server that ignores Range may return a full file.
            length = expected = response.content_length
            if length is not None and length > maximum:
                raise ValueError("HappyWan content too large")
        else:
            # Never append a full response to previous ranges (or mix changed assets).
            raise APIError(response.status)

        size = 0
        async for chunk in response.content.iter_chunked(256 * 1024):
            size += len(chunk)
            if start + size > maximum:
                raise ValueError("HappyWan content too large")
            if expected is not None and size > expected:
                raise APIError(response.status)
            handle.write(chunk)
        if expected is not None and size != expected:
            raise aiohttp.ClientPayloadError("Incomplete HappyWan content range")
        return start + size, length if length is not None else size, validator


async def download_content(operation, destination, *, maximum, max_elapsed=None):
    row = await _record(operation)
    if not row or not row["request_id"] or row["origin"] != _origin():
        raise APIError()
    budget = _int_setting("NEIRONYCH_HAPPYWAN_DOWNLOAD_TIMEOUT_SECONDS", 180, 15, 600)
    if max_elapsed is not None:
        budget = min(budget, max_elapsed)
    # A stalled connection should release the result poller instead of consuming
    # the whole wall-clock budget. The outer deadline also bounds all retries.
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=12, sock_read=15)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".happywan-", dir=destination.parent)
    try:
        with os.fdopen(fd, "w+b") as handle:
            async with asyncio.timeout(budget):
                async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
                    url = row["origin"] + f"/v1/videos/{row['request_id']}/content"
                    start = 0
                    total = validator = None
                    while total is None or start < total:
                        for attempt in range(3):
                            handle.seek(start)
                            handle.truncate()
                            try:
                                next_start, total, validator = await _read_content_range(
                                    session, url, handle, start=start, total=total,
                                    maximum=maximum, validator=validator,
                                )
                                break
                            except (TimeoutError, aiohttp.ClientConnectionError,
                                    aiohttp.ClientPayloadError, APIError) as exc:
                                if isinstance(exc, APIError) and (
                                    exc.status not in {429, 500, 502, 503, 504}
                                    or exc.retry_after > 2
                                ):
                                    raise
                                if attempt == 2:
                                    raise
                                logger.warning("happywan_content_retry operation=%s offset=%s attempt=%s reason=%s",
                                               operation, start, attempt + 1, type(exc).__name__)
                                await asyncio.sleep(max(0.25, getattr(exc, "retry_after", 0)))
                        start = next_start
                    handle.seek(0)
                    prefix = handle.read(24)
                    if start < 12 or prefix[4:8] != b"ftyp":
                        raise ValueError("HappyWan content is not MP4")
        os.replace(temporary, destination)
        return str(destination)
    except APIError as exc:
        if exc.status == 429 or (exc.status is not None and exc.status >= 500):
            async with db_backend.connect() as db:
                await db.execute("UPDATE happywan_native_operations SET next_attempt_epoch=?,last_http=? WHERE operation_id=?",
                                 (_now() + max(12, exc.retry_after), exc.status, operation))
                await db.commit()
        raise
    finally:
        Path(temporary).unlink(missing_ok=True)


async def archive_web_content(operation, task_id, asset_key):
    from bot.services.media_storage import is_s3_enabled, persist_upload_file
    if not is_s3_enabled():
        raise RuntimeError("Web result delivery requires durable S3 storage")
    with tempfile.TemporaryDirectory(prefix="happywan-web-") as folder:
        path = await download_content(operation, Path(folder) / "result.mp4",
                                      maximum=_int_setting("WEB_GENERATION_MAX_VIDEO_BYTES", 400 * 1024**2, 1_000_000, 2 * 1024**3),
                                      max_elapsed=120)
        return await asyncio.to_thread(persist_upload_file, f"web_results/{task_id}/{asset_key}.mp4", path,
                                       content_type="video/mp4", cache_control="private, max-age=31536000, immutable")
