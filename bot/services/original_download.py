"""Attachment delivery for existing public uploads; never fetch arbitrary URLs.

The opaque upload path grants exactly the same access as /uploads/. Private
Genjutsu media stays on its signed route with its original signature/expiry.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import logging
import re
import secrets
import time
from pathlib import PurePosixPath
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

from aiohttp import web

from bot.config import config
from bot.services import media_storage

logger = logging.getLogger(__name__)
DOWNLOAD_PREFIX = "/api/media-download/"
_PRIVATE_HEADERS = {
    "Cache-Control": "private, no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


def original_download_url(source: str) -> str:
    """Convert our public preview capability only; retain external/signed URLs."""
    from bot.services.media_input_utils import _static_upload_hosts

    value = str(source or "")
    try:
        parsed = urlsplit(value)
        relative = not parsed.scheme and not parsed.netloc
        own_origin = (
            parsed.scheme in {"http", "https"}
            and (parsed.hostname or "").lower() in _static_upload_hosts()
            and not parsed.username and not parsed.password
            and parsed.port in {None, 80, 443}
        )
        if not (relative or own_origin):
            return value
        query = parse_qsl(parsed.query, keep_blank_values=True)
        if parsed.path.startswith("/genjutsu/media/"):
            # Download is a presentation option on this existing signed route.
            query = [(k, v) for k, v in query if k != "download"] + [("download", "1")]
            return urlunsplit(parsed._replace(query=urlencode(query)))
        if not parsed.path.startswith("/uploads/"):
            return value
        # Never strip an unknown token, version, or signature from a capability.
        if any(key != "download" for key, _ in query):
            return value
        path = unquote(parsed.path[len("/uploads/"):])
        media_storage._validate_relative_path(path)
        return config.static_base_url.rstrip("/") + DOWNLOAD_PREFIX + quote(path, safe="/")
    except ValueError:
        return value


_VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".m4v"}
_NATIVE_CORS = {
    "Access-Control-Allow-Origin": "https://web.telegram.org",
    "Access-Control-Expose-Headers": "Content-Disposition, Content-Length, Content-Range, Accept-Ranges",
}
_NATIVE_STREAMS = asyncio.Semaphore(8)
_PAGE_TTL = 7 * 86400
_STREAM_TTL = 15 * 60


def _native_signature(kind: str, relative: str, expires: int) -> str:
    return hmac.new(
        config.BOT_TOKEN.encode(),
        f"neuromix-native-download-v1\n{kind}\n{expires}\n{relative}".encode(),
        hashlib.sha256,
    ).hexdigest()


def _native_query(kind: str, relative: str, ttl: int) -> str:
    expires = int(time.time()) + ttl
    return urlencode({"native": kind, "expires": expires, "sig": _native_signature(kind, relative, expires)})


def _require_native_capability(request: web.Request, relative: str, kind: str) -> None:
    expiry = request.query.get("expires", "")
    supplied = request.query.get("sig", "")
    if (
        not config.BOT_TOKEN or PurePosixPath(relative).suffix.lower() not in _VIDEO_EXTENSIONS
        or not re.fullmatch(r"[0-9]{1,12}", expiry)
        or not re.fullmatch(r"[a-f0-9]{64}", supplied)
        or int(expiry) < int(time.time())
        or not hmac.compare_digest(supplied, _native_signature(kind, relative, int(expiry)))
    ):
        raise web.HTTPNotFound(headers=_PRIVATE_HEADERS)


def _native_video_target(source: str) -> tuple[str, str] | None:
    if not config.BOT_TOKEN:
        return None
    target = original_download_url(source)
    parts = urlsplit(target)
    app = urlsplit(config.mini_app_url or "")
    if (
        target == source or parts.scheme != "https" or app.scheme != "https"
        or parts.netloc != app.netloc or not parts.path.startswith(DOWNLOAD_PREFIX)
        or parts.query or parts.fragment
    ):
        return None
    relative = unquote(parts.path[len(DOWNLOAD_PREFIX):])
    if PurePosixPath(relative).suffix.lower() not in _VIDEO_EXTENSIONS:
        return None
    return target, relative


def video_download_mini_app_url(source: str) -> str | None:
    """Mint a scoped optional WebApp launch only for existing managed video capabilities."""
    if not (managed := _native_video_target(source)):
        return None
    target, relative = managed
    return target + "?" + _native_query("page", relative, _PAGE_TTL)


def studio_video_download(task: dict) -> dict[str, str] | None:
    """Describe the already-authorized result, never inputs or provider links."""
    if task.get("type") != "video" or task.get("status") != "completed":
        return None
    source = task.get("result_url")
    if not isinstance(source, str):
        return None
    attachment = original_download_url(source)
    if attachment == source or not urlsplit(attachment).path.startswith(DOWNLOAD_PREFIX):
        return None
    result = {"browser_url": attachment}
    if managed := _native_video_target(source):
        target, relative = managed
        result.update(
            native_url=target + "?" + _native_query("stream", relative, _STREAM_TTL),
            file_name=PurePosixPath(relative).name,
        )
    return result


def _native_page(relative: str) -> web.Response:
    nonce = secrets.token_urlsafe(24)
    direct = DOWNLOAD_PREFIX + quote(relative, safe="/")
    stream = direct + "?" + _native_query("stream", relative, _STREAM_TTL)
    # Keep both buttons functional without JS. Native downloads never expose a provider URL.
    body = """<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Скачать видео</title>
<style nonce="{nonce}">body{{color:#f4edff;background:#211832;font:17px system-ui;padding:30px 20px;max-width:480px;margin:auto}}a{{color:#ead9ff;display:block;padding:13px;border:1px solid #a87cef;border-radius:12px;margin:12px 0}}#save{{background:#764ac2;color:white}}</style>
<h1>Скачать видео</h1>
<p>На iPhone подтвердите скачивание в Telegram. Если окно не открылось, воспользуйтесь браузером. Если ссылка устарела, откройте эту страницу заново.</p>
<a id="save" href="{stream}" data-native="{stream}" data-name="{name}">Скачать видео</a>
<a id="browser" href="{stream}" target="_blank" rel="noopener noreferrer">Открыть в браузере</a>
<p id="status" role="status"></p>
<script nonce="{nonce}" src="https://telegram.org/js/telegram-web-app.js?59"></script>
<script nonce="{nonce}">
const app = window.Telegram?.WebApp;
const save = document.querySelector('#save');
const browser = document.querySelector('#browser');
const status = document.querySelector('#status');
const supported = app?.platform === 'ios' && app?.isVersionAtLeast?.('8.0') && typeof app.downloadFile === 'function';
let pending = false;
function openNative(event) {{
  if (!supported) return;
  event?.preventDefault();
  if (pending) return;
  pending = true;
  try {{
    app.downloadFile({{url: new URL(save.dataset.native, location.origin).href, file_name: save.dataset.name}}, accepted => {{
      pending = false;
      status.textContent = accepted ? 'Скачивание запущено' : 'Можно повторить или открыть в браузере';
    }});
  }} catch {{
    pending = false;
    status.textContent = 'Не удалось открыть скачивание в Telegram. Откройте в браузере.';
  }}
}}
save.addEventListener('click', openNative);
if (app?.platform && app.platform !== 'unknown' && typeof app.openLink === 'function') {{
  browser.addEventListener('click', event => {{
    try {{ app.openLink(browser.href); event.preventDefault(); }} catch {{}}
  }});
}}
app?.ready?.();
if (supported) openNative();
</script></html>""".format(
        nonce=nonce, stream=html.escape(stream, quote=True),
        name=html.escape(PurePosixPath(relative).name, quote=True),
    )
    return web.Response(text=body, content_type="text/html", headers={
        **_PRIVATE_HEADERS,
        "Content-Security-Policy": f"default-src 'none'; script-src 'nonce-{nonce}' https://telegram.org; style-src 'nonce-{nonce}'; base-uri 'none'; form-action 'none'",
    })


async def _native_s3_stream(request: web.Request, relative: str, disposition: str) -> web.StreamResponse:
    range_header = request.headers.get("Range")
    if range_header and not re.fullmatch(r"bytes=(?:[0-9]{1,20}-[0-9]{0,20}|-[0-9]{1,20})", range_header):
        raise web.HTTPRequestRangeNotSatisfiable(headers={**_PRIVATE_HEADERS, **_NATIVE_CORS})
    if _NATIVE_STREAMS.locked():
        raise web.HTTPServiceUnavailable(headers={**_PRIVATE_HEADERS, **_NATIVE_CORS, "Retry-After": "5"})

    async with _NATIVE_STREAMS:
        settings = media_storage.S3Settings.from_config()
        client = media_storage._s3_client(settings)
        key = media_storage.object_key(relative, settings)
        params = {"Bucket": settings.bucket, "Key": key}
        if range_header:
            params["Range"] = range_header
        try:
            obj = await asyncio.to_thread(client.get_object, **params)
        except Exception as exc:
            if media_storage._missing_response(exc):
                raise web.HTTPNotFound(headers={**_PRIVATE_HEADERS, **_NATIVE_CORS}) from None
            if (getattr(exc, "response", {}) or {}).get("Error", {}).get("Code") == "InvalidRange":
                raise web.HTTPRequestRangeNotSatisfiable(headers={**_PRIVATE_HEADERS, **_NATIVE_CORS}) from None
            raise
        body = obj["Body"]
        headers = {
            **_PRIVATE_HEADERS, **_NATIVE_CORS,
            "Content-Disposition": disposition,
            "Content-Type": obj.get("ContentType") or "application/octet-stream",
            "Content-Length": str(int(obj["ContentLength"])),
            "Accept-Ranges": "bytes",
        }
        if obj.get("ContentRange"):
            headers["Content-Range"] = obj["ContentRange"]
        response = web.StreamResponse(status=206 if "Content-Range" in headers else 200, headers=headers)
        try:
            await response.prepare(request)
            while chunk := await asyncio.to_thread(body.read, 128 * 1024):
                await response.write(chunk)
            await response.write_eof()
        except (ConnectionError, asyncio.CancelledError):
            raise
        except Exception:  # noqa: BLE001 - response stream boundary.
            # Headers are already committed; terminate so clients don't accept a truncated file.
            if request.transport is not None:
                request.transport.close()
            logger.warning("Native media download interrupted")
        finally:
            body.close()
        return response


async def original_download(request: web.Request) -> web.StreamResponse:
    try:
        relative = media_storage._validate_relative_path(request.match_info["path"])
        disposition = media_storage.attachment_content_disposition(relative)
        headers = dict(_PRIVATE_HEADERS)
        native = request.query.get("native")
        if native is not None:
            if native not in {"page", "stream"}:
                raise web.HTTPNotFound(headers=_PRIVATE_HEADERS)
            _require_native_capability(request, relative, native)
            if native == "page":
                return _native_page(relative)
            headers.update(_NATIVE_CORS)
        if media_storage.is_s3_enabled():
            if native == "stream" and request.method == "GET":
                return await _native_s3_stream(request, relative, disposition)
            if request.method == "HEAD":
                # Selectel ignores response header overrides on signed HEAD.
                # Supply our attachment headers using a metadata-only request.
                metadata = await asyncio.to_thread(media_storage.head_upload_metadata, relative)
                if metadata is None:
                    raise web.HTTPNotFound(headers=_PRIVATE_HEADERS)
                return web.Response(headers={
                    **headers,
                    "Content-Disposition": disposition,
                    "Content-Length": str(int(metadata["ContentLength"])),
                    "Content-Type": metadata.get("ContentType") or "application/octet-stream",
                    "Accept-Ranges": "bytes",
                })
            location = await asyncio.to_thread(
                media_storage.presigned_upload_url, relative,
                method=request.method, download=True,
            )
            # Preserve HEAD and Range through the redirect. Only S3 serves bytes.
            raise web.HTTPTemporaryRedirect(location=location, headers=_PRIVATE_HEADERS)
        path = media_storage.local_upload_path(relative)
        if not path.is_file():
            raise web.HTTPNotFound(headers=_PRIVATE_HEADERS)
        return web.FileResponse(path, headers={
            **headers, "Content-Disposition": disposition,
        })
    except ValueError:
        raise web.HTTPNotFound(headers=_PRIVATE_HEADERS) from None
    except web.HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - HTTP boundary hides storage/config internals.
        # Do not log a bearer URL, S3 signature, or customer filename.
        logger.error(
            "Original download unavailable: method=%s error_type=%s",
            request.method, type(exc).__name__[:64],
        )
        raise web.HTTPServiceUnavailable(
            text="Media temporarily unavailable", headers={**_PRIVATE_HEADERS, **_NATIVE_CORS},
        ) from None


def setup_original_download_routes(app: web.Application) -> None:
    app.router.add_get(DOWNLOAD_PREFIX + "{path:.*}", original_download)
