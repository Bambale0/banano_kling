from __future__ import annotations

from dataclasses import replace
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

import bot.services.wan3_prime_storage as storage_module
from bot import database
from bot.services import reference_storage_service
from bot.services.wan3_prime_lifecycle import Wan3PrimeActor
from bot.services.wan3_prime_media import Wan3PrimeValidationError
from bot.services.wan3_prime_storage import (
    CHUNK_SIZE,
    wan3_prime_probe,
    wan3_prime_storage,
)


async def actor() -> Wan3PrimeActor:
    user = await database.get_or_create_user(919191)
    return Wan3PrimeActor(user_id=user.id, telegram_id=919191)


def png_bytes() -> bytes:
    image = Image.new("RGB", (320, 240), (12, 34, 56))
    buf = BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.asyncio
async def test_chunked_upload_roundtrip_records_owned_media_and_probe():
    a = await actor()
    buffer = BytesIO()
    image = Image.new("RGBA", (320, 240), (0, 0, 0, 0))
    image.paste((12, 34, 56, 255), (0, 0, 160, 240))
    image.save(buffer, format="PNG")
    raw = buffer.getvalue()
    init = await wan3_prime_storage.init_upload(
        a,
        kind="image",
        filename="sample.png",
        size=len(raw),
        content_type="image/png",
    )
    assert init["chunk_size"] == CHUNK_SIZE
    await wan3_prime_storage.save_chunk(a, upload_id=init["upload_id"], index=0, total=1, chunk=raw)
    completed = await wan3_prime_storage.complete_upload(a, upload_id=init["upload_id"])

    assert completed["ok"] is True
    assert completed["kind"] == "image"
    assert completed["url"].startswith("/uploads/") or "/uploads/" in completed["url"]

    info = await wan3_prime_probe.probe_url(completed["url"], kind="image")
    assert info.width == 320
    assert info.height == 240
    assert completed["filename"] == "sample.jpg"
    assert completed["url"].endswith(".jpg")
    assert info.extension == ".jpg"
    assert info.has_alpha is False
    assert info.size_bytes == completed["size"]
    with Image.open(Path(info.path)) as jpeg:
        assert jpeg.format == "JPEG"
        assert jpeg.mode == "RGB"
        assert jpeg.getpixel((300, 120)) == (255, 255, 255)
        assert all(abs(actual - expected) < 4 for actual, expected in zip(jpeg.getpixel((20, 120)), (12, 34, 56)))


@pytest.mark.asyncio
async def test_chunk_retry_same_hash_ok_changed_hash_conflict():
    a = await actor()
    raw = png_bytes()
    init = await wan3_prime_storage.init_upload(
        a,
        kind="image",
        filename="retry.png",
        size=len(raw),
        content_type="image/png",
    )
    await wan3_prime_storage.save_chunk(a, upload_id=init["upload_id"], index=0, total=1, chunk=raw)
    await wan3_prime_storage.save_chunk(a, upload_id=init["upload_id"], index=0, total=1, chunk=raw)
    # Keep the declared size unchanged so this reaches the hash guard rather
    # than accidentally testing only the earlier size validator.
    changed = bytes([raw[0] ^ 1]) + raw[1:]
    with pytest.raises(Wan3PrimeValidationError, match="Chunk hash changed") as rejected:
        await wan3_prime_storage.save_chunk(a, upload_id=init["upload_id"], index=0, total=1, chunk=changed)
    assert rejected.value.status == 409


@pytest.mark.asyncio
async def test_trend_preview_chunks_are_admin_only_idempotent_and_saved_as_trend(monkeypatch, tmp_path):
    monkeypatch.setattr(storage_module, "CHUNK_ROOT", tmp_path / "chunks")
    part_size = storage_module.TREND_PREVIEW_CHUNK_SIZE
    raw = b"\x00\x00\x00\x18ftypisom" + b"x" * (part_size + 3 - 12)
    owner = await actor()
    admin = replace(owner, is_admin=True)
    metadata = {
        "kind": "trend_video_preview",
        "filename": "preview.mp4",
        "size": len(raw),
        "content_type": "video/mp4",
    }
    with pytest.raises(Wan3PrimeValidationError) as denied:
        await wan3_prime_storage.init_upload(owner, **metadata)
    assert denied.value.status == 403
    upload = await wan3_prime_storage.init_upload(admin, **metadata)
    assert upload["chunk_size"] == part_size
    assert 1 <= upload["retry_policy"]["chunk_retries"] <= 5
    assert upload["retry_policy"]["finalization_budget_ms"] >= 120_000
    upload_id = upload["upload_id"]
    with pytest.raises(Wan3PrimeValidationError) as denied:
        await wan3_prime_storage.save_chunk(owner, upload_id=upload_id, index=0, total=2, chunk=raw[:part_size])
    assert denied.value.status == 403

    await wan3_prime_storage.save_chunk(admin, upload_id=upload_id, index=0, total=2, chunk=raw[:part_size])
    await wan3_prime_storage.save_chunk(admin, upload_id=upload_id, index=0, total=2, chunk=raw[:part_size])
    with pytest.raises(Wan3PrimeValidationError):
        await wan3_prime_storage.complete_upload(admin, upload_id=upload_id)
    await wan3_prime_storage.save_chunk(admin, upload_id=upload_id, index=1, total=2, chunk=raw[part_size:])
    calls = []

    async def save_preview(telegram_id, data, **kwargs):
        calls.append((telegram_id, data, kwargs))
        return "/uploads/refs/video/example.mp4", None

    monkeypatch.setattr(reference_storage_service, "save_reference_file", save_preview)
    answer = await wan3_prime_storage.complete_upload(admin, upload_id=upload_id)
    assert answer == await wan3_prime_storage.complete_upload(admin, upload_id=upload_id)
    assert answer["kind"] == "video"
    assert answer["size"] == len(raw)
    assert len(calls) == 1
    assert calls[0][0:2] == (admin.telegram_id, raw)
    assert calls[0][2]["source"] == "miniapp_trend"
    assert not (tmp_path / "chunks" / upload_id).exists()


@pytest.mark.asyncio
@pytest.mark.parametrize(("fmt", "mode", "size", "reason"), [
    ("JPEG", "RGB", (239, 320), "dimensions"),
    ("JPEG", "RGB", (1921, 240), "aspect_ratio"),
    ("GIF", "RGB", (320, 240), "image_format"),
    ("PNG", "RGBA", (320, 240), "image_alpha"),
    (None, "RGB", (320, 240), "image_decode"),
])
async def test_image_rejection_reason(tmp_path, fmt, mode, size, reason):
    path = tmp_path / "private.jpg"
    if fmt:
        Image.new(mode, size).save(path, format=fmt)
    else:
        path.write_bytes(b"not an image")
    with pytest.raises(Wan3PrimeValidationError) as rejected:
        await wan3_prime_probe.probe_file(str(path), kind="image")
    assert rejected.value.status == 400
    assert rejected.value.code == "validation_error"
    assert rejected.value.diagnostic_reason == reason
