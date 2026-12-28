"""Private staging and publication-scoped delivery of explicitly uploaded choices."""
from __future__ import annotations

import asyncio
import io
import json
import re
import shutil
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import web
from PIL import Image, ImageOps

from bot import db as db_backend
from bot.config import config

_ROOT = Path("data/happywan-repeat-choices")
_ID = re.compile(r"[a-f0-9]{32}")
_DRAFT = "happywan-choice-draft:"
_MAX_BYTES = 20 * 1024**2


def choice_url(source_id: int, asset_id: str) -> str:
    scope = "repeat-choice" if source_id > 0 else "trend-repeat-choice"
    return f"{config.mini_app_url.rstrip('/')}/api/happywan/{scope}/{abs(source_id)}/{asset_id}.jpg"


def choice_identity(url: str) -> tuple[int, str] | None:
    match = re.search(r"/api/happywan/(repeat-choice|trend-repeat-choice)/([1-9][0-9]{0,18})/([a-f0-9]{32})\.jpg$",
                      urlsplit(url).path)
    if not match:
        return None
    source_id = int(match[2]) if match[1] == "repeat-choice" else -int(match[2])
    return (source_id, match[3]) if choice_url(source_id, match[3]) == url else None


def private_choice_path(url: str) -> Path | None:
    identity = choice_identity(url)
    return _ROOT / f"{identity[1]}.jpg" if identity else None


def _write_choice(path: Path, raw: bytes) -> None:
    _ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    with Image.open(io.BytesIO(raw)) as opened:
        if opened.width * opened.height > 40_000_000 or min(opened.size) < 240 or max(opened.size) > 8 * min(opened.size):
            raise ValueError("Invalid image dimensions")
        image = ImageOps.exif_transpose(opened).convert("RGB")
        image.thumbnail((2048, 2048))
        if min(image.size) < 240:
            raise ValueError("Invalid resized dimensions")
        with path.open("xb") as file:
            image.save(file, format="JPEG", quality=92)


def _draft_cutoff() -> str:
    from bot.services.wan3_prime_storage_policy import positive_setting

    ttl = positive_setting("WAN3_UNUSED_MEDIA_TTL_SECONDS", 86400)
    return (datetime.now(UTC) - timedelta(seconds=ttl)).replace(tzinfo=None).isoformat(sep=" ")


async def _lock_actor(db, actor_telegram_id: int) -> None:
    await db.execute("BEGIN" if db_backend.is_postgres() else "BEGIN IMMEDIATE")
    if db_backend.is_postgres():
        lock = await (await db.execute(
            "SELECT id FROM users WHERE telegram_id = ? FOR UPDATE", (actor_telegram_id,),
        )).fetchone()
        if not lock:
            raise ValueError("Аккаунт не найден")


async def stage_choice(raw: bytes, *, actor_telegram_id: int) -> str:
    if not raw or len(raw) > _MAX_BYTES:
        raise ValueError("Invalid image size")
    asset = uuid.uuid4().hex
    path = _ROOT / f"{asset}.jpg"
    from bot.repeat_personalization import MAX_CHOICES
    from bot.services.wan3_prime_storage_policy import positive_setting
    from bot.trend_user_fields import MAX_USER_FIELDS

    pending_limit = MAX_USER_FIELDS * MAX_CHOICES
    commit_started = False
    try:
        async with db_backend.connect() as db:
            await _lock_actor(db, actor_telegram_id)
            # No periodic sweep: one bounded cleanup for this same authenticated
            # actor. Preparation refreshes a staged asset lease under the
            # same row lock; every ever-published asset is always excluded.
            stale = await (await db.execute(
                "SELECT a.asset_path FROM generation_repeat_choice_uploads a WHERE a.owner_telegram_id = ? "
                "AND a.published_generation_id IS NULL AND a.published_once = 0 AND a.created_at < ? "
                "ORDER BY a.created_at LIMIT 12"
                + (" FOR UPDATE OF a" if db_backend.is_postgres() else ""),
                (actor_telegram_id, _draft_cutoff()),
            )).fetchall()
            for row in stale:
                prior = row[0]
                if not _ID.fullmatch(prior):
                    continue
                try:
                    (_ROOT / f"{prior}.jpg").unlink(missing_ok=True)
                except OSError:
                    continue
                await db.execute(
                    "DELETE FROM generation_repeat_choice_uploads WHERE asset_path = ? AND owner_telegram_id = ? "
                    "AND published_generation_id IS NULL AND published_once = 0",
                    (prior, actor_telegram_id),
                )
            count = await (await db.execute(
                "SELECT COUNT(*) FROM generation_repeat_choice_uploads "
                "WHERE owner_telegram_id = ? AND published_once = 0",
                (actor_telegram_id,),
            )).fetchone()
            if int(count[0]) >= pending_limit:
                raise ValueError("Достигнут предел черновиков вариантов")
            volume = _ROOT.parent if _ROOT.parent.exists() else Path(".")
            free = (await asyncio.to_thread(shutil.disk_usage, volume)).free
            if free - len(raw) < positive_setting("WAN3_UPLOAD_MIN_FREE_BYTES", 1024**3):
                raise ValueError("Недостаточно места для вариантов. Попробуйте позже")
            write = asyncio.create_task(asyncio.to_thread(_write_choice, path, raw))
            try:
                await asyncio.shield(write)
            except asyncio.CancelledError:
                await asyncio.gather(write, return_exceptions=True)
                raise
            await db.execute(
                "INSERT INTO generation_repeat_choice_uploads (asset_path, owner_telegram_id) VALUES (?, ?)",
                (asset, actor_telegram_id),
            )
            commit_started = True
            await db.commit()
    except BaseException:
        # Keep a staged file if commit acknowledgement was lost; the private
        # registry remains authoritative and does not expose it either way.
        if not commit_started:
            path.unlink(missing_ok=True)
        raise
    return _DRAFT + asset


async def prepare_author_choices(raw_fields, *, source_id: int, actor_telegram_id: int):
    if not isinstance(raw_fields, list):
        return raw_fields
    from bot.services.wan3_prime_trends import init_trend_schema

    await init_trend_schema()
    result = []
    async with db_backend.connect() as db:
        await _lock_actor(db, actor_telegram_id)
        for field in raw_fields:
            if not isinstance(field, dict) or not field.get("image_choices"):
                result.append(field)
                continue
            if type(field.get("image_slot_index")) is not int:
                raise ValueError("Выберите, какое фото заменяет каждая группа вариантов")
            if not isinstance(field["image_choices"], list):
                raise ValueError("Некорректные варианты изображений")  # noqa: TRY004 - HTTP validation contract
            choices = []
            for item in field["image_choices"]:
                if not isinstance(item, dict):
                    raise ValueError("Некорректный вариант изображения")  # noqa: TRY004 - HTTP validation contract
                url = str(item.get("image_url") or "")
                identity = choice_identity(url)
                asset = url.removeprefix(_DRAFT) if url.startswith(_DRAFT) else (
                    identity[1] if identity and identity[0] == source_id else ""
                )
                if not _ID.fullmatch(asset):
                    raise ValueError("Загрузите фотографии вариантов из своего аккаунта")
                cursor = await db.execute(
                    "UPDATE generation_repeat_choice_uploads "
                    "SET created_at = CASE WHEN published_once = 0 THEN CURRENT_TIMESTAMP ELSE created_at END "
                    "WHERE asset_path = ? AND owner_telegram_id = ? "
                    "AND (published_once = 1 OR created_at >= ?) "
                    "AND (published_generation_id = ? OR (published_generation_id IS NULL AND NOT EXISTS (SELECT 1 FROM happywan_trend_choice_uploads t WHERE t.asset_path = generation_repeat_choice_uploads.asset_path) AND NOT EXISTS (SELECT 1 FROM generic_trend_choice_uploads t WHERE t.asset_path = generation_repeat_choice_uploads.asset_path)))",
                    (asset, actor_telegram_id, _draft_cutoff(), source_id),
                )
                if cursor.rowcount != 1 or not (_ROOT / f"{asset}.jpg").is_file():
                    raise ValueError("Загрузите фотографии вариантов из своего аккаунта")
                choices.append({**item, "image_url": choice_url(source_id, asset)})
            result.append({**field, "image_choices": choices})
        await db.commit()
    return result


async def write_choices_in_publication(db, source, grant, *, actor_telegram_id: int, fields):
    """Called under the canonical source publication lock; never commits on its own."""
    from bot.repeat_personalization import (
        repeat_image_mode_supported,
        validate_catalog_slots,
    )

    source = dict(source)
    source_id = int(source["id"])
    if source.get("model") not in {"happywan", "happywan_prime"} or source.get("telegram_id") != actor_telegram_id:
        raise ValueError("Нельзя менять варианты этой публикации")
    if any(field.get("image_choices") for field in fields) and not repeat_image_mode_supported(source):
        raise ValueError("Изображения вариантов недоступны в режиме этой работы")
    validate_catalog_slots(source, fields, grant)
    attached = set()
    for field in fields:
        for option in field.get("image_choices") or ():
            identity = choice_identity(option["image_url"])
            if not identity or identity[0] != source_id or not (_ROOT / f"{identity[1]}.jpg").is_file():
                raise ValueError("Фотография варианта недоступна. Загрузите её заново")
            attached.add(identity[1])
    await db.execute(
        "UPDATE generation_repeat_choice_uploads SET published_generation_id = NULL "
        "WHERE published_generation_id = ? AND owner_telegram_id = ?", (source_id, actor_telegram_id),
    )
    for asset in sorted(attached):
        cursor = await db.execute(
            "UPDATE generation_repeat_choice_uploads SET published_generation_id = ?, published_once = 1 "
            "WHERE asset_path = ? AND owner_telegram_id = ? AND (published_once = 1 OR created_at >= ?) "
            "AND (published_generation_id = ? OR (published_generation_id IS NULL AND NOT EXISTS (SELECT 1 FROM happywan_trend_choice_uploads t WHERE t.asset_path = generation_repeat_choice_uploads.asset_path) AND NOT EXISTS (SELECT 1 FROM generic_trend_choice_uploads t WHERE t.asset_path = generation_repeat_choice_uploads.asset_path)))",
            (source_id, asset, actor_telegram_id, _draft_cutoff(), source_id),
        )
        if cursor.rowcount != 1:
            raise ValueError("Вариант просрочен. Загрузите фотографию заново")
    await db.execute(
        "INSERT INTO generation_repeat_personalization "
        "(generation_id, fields_json, write_token, updated_by_telegram_id) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(generation_id) DO UPDATE SET fields_json = excluded.fields_json, "
        "write_token = excluded.write_token, updated_by_telegram_id = excluded.updated_by_telegram_id, "
        "updated_at = CURRENT_TIMESTAMP",
        (source_id, json.dumps(fields, ensure_ascii=False), uuid.uuid4().hex, actor_telegram_id),
    )


def manual_trend_fields(raw_fields, *, prompt: str, trend_id: int):
    from bot.repeat_personalization import normalize_repeat_fields

    if not isinstance(raw_fields, list) or not raw_fields:
        raise ValueError("Добавьте параметры повтора")
    pending = []
    for field in raw_fields:
        if not isinstance(field, dict):
            raise ValueError("Некорректный параметр повтора")  # noqa: TRY004 - HTTP validation contract
        if "image_choices" not in field and "image_slot_index" not in field and not field.get("allow_custom_image"):
            pending.append({**field, "_explicit_type": field.get("type") in ("text", "number", "date")})
            continue
        if (type(field.get("image_slot_index")) is not int
                or not isinstance(field.get("image_choices"), list) or not field["image_choices"]):
            raise ValueError("Выберите заменяемое фото и добавьте варианты")
        options = []
        for option in field["image_choices"]:
            token = option.get("image_url") if isinstance(option, dict) else None
            if not isinstance(token, str) or not token.startswith(_DRAFT) or not _ID.fullmatch(token[len(_DRAFT):]):
                raise ValueError("Загрузите варианты фото в редакторе тренда")
            options.append({**option, "image_url": choice_url(-trend_id, token[len(_DRAFT):])})
        pending.append({**field, "image_choices": options, "allow_custom_image": True})
    return normalize_repeat_fields(pending, prompt=prompt, allow_happywan_choices=True)


async def attach_trend_choices(db, *, trend_id: int, owner_telegram_id: int, fields, generic: bool = False):
    assets = {choice_identity(option["image_url"]) for field in fields for option in field.get("image_choices") or ()}
    if any(not item or item[0] != -trend_id for item in assets):
        raise ValueError("Фотография варианта недоступна")
    for asset in sorted(item[1] for item in assets if item):
        if not (_ROOT / f"{asset}.jpg").is_file():
            raise ValueError("Фотография варианта недоступна")
        updated = await db.execute(
            "UPDATE generation_repeat_choice_uploads SET published_once = 1 "
            "WHERE asset_path = ? AND owner_telegram_id = ? AND published_once = 0 "
            "AND published_generation_id IS NULL AND created_at >= ?",
            (asset, owner_telegram_id, _draft_cutoff()),
        )
        if updated.rowcount != 1:
            raise ValueError("Загрузите свежие фотографии вариантов из своего аккаунта")
        await db.execute(
            ("INSERT INTO generic_trend_choice_uploads (asset_path, trend_id) VALUES (?, ?)" if generic
             else "INSERT INTO happywan_trend_choice_uploads (asset_path, trend_id) VALUES (?, ?)"),
            (asset, trend_id),
        )


async def _published_trend_paths(identities: set[tuple[int, str]]) -> dict[tuple[int, str], Path]:
    if not identities:
        return {}
    pairs = sorted(identities)
    predicate = " OR ".join("(t.trend_id = ? AND a.asset_path = ?)" for _ in pairs)
    parameters = tuple(part for trend_id, asset in pairs for part in (-trend_id, asset))
    async with db_backend.connect() as db:
        rows = await (await db.execute(
            "SELECT t.trend_id, a.asset_path, t.recipe_json FROM happywan_trend_choice_uploads a "
            "JOIN wan3_prime_trend_recipes t ON t.trend_id = a.trend_id "
            "JOIN user_prompts p ON p.id = t.trend_id "
            "WHERE p.status = 'approved' AND p.is_public "
            "AND p.model IN ('wan_3', 'wan_3_prime', 'happywan', 'happywan_prime') AND (" + predicate + ")",
            parameters,
        )).fetchall()
        generic_rows = await (await db.execute(
            "SELECT p.id, a.asset_path, p.generation_settings FROM generic_trend_choice_uploads a "
            "JOIN user_prompts p ON p.id = a.trend_id "
            "WHERE p.status = 'approved' AND p.is_public AND (" + predicate.replace("t.trend_id", "p.id") + ")",
            parameters,
        )).fetchall()
    result = {}
    for row in rows:
        identity = (-int(row[0]), str(row[1]))
        fields = json.loads(row[2]).get("_manual_photo_options") or []
        expected = choice_url(*identity)
        path = _ROOT / f"{identity[1]}.jpg"
        if path.is_file() and any(
            item.get("image_url") == expected for field in fields for item in field.get("image_choices") or ()
        ):
            result[identity] = path
    for row in generic_rows:
        identity = (-int(row[0]), str(row[1]))
        settings = json.loads(row[2])
        if settings.get("generic_photo_choices_version") != 1:
            continue
        expected = choice_url(*identity)
        path = _ROOT / f"{identity[1]}.jpg"
        if path.is_file() and any(
            item.get("image_url") == expected for slot in settings.get("reference_slots") or []
            for item in slot.get("image_choices") or ()
        ):
            result[identity] = path
    return result


async def _published_paths(identities: set[tuple[int, str]]) -> dict[tuple[int, str], Path]:
    if not identities or any(not _ID.fullmatch(asset_id) for _, asset_id in identities):
        return {}
    trend_results = await _published_trend_paths({pair for pair in identities if pair[0] < 0})
    pairs = sorted(pair for pair in identities if pair[0] > 0)
    if not pairs:
        return trend_results
    predicate = " OR ".join("(g.id = ? AND a.asset_path = ?)" for _ in pairs)
    parameters = tuple(part for pair in pairs for part in pair)
    async with db_backend.connect() as db:
        rows = await (await db.execute(
            "SELECT g.id, a.asset_path, p.fields_json FROM generation_repeat_choice_uploads a "
            "JOIN generation_tasks g ON g.id = a.published_generation_id AND g.telegram_id = a.owner_telegram_id "
            "JOIN generation_repeat_personalization p ON p.generation_id = g.id "
            "WHERE g.status = 'completed' AND (g.is_public_feed OR g.is_profile_visible) "
            "AND COALESCE(g.result_url, '') <> '' AND (" + predicate + ")",
            parameters,
        )).fetchall()
    result = trend_results
    from bot.repeat_personalization import _decode_fields

    for row in rows:
        source_id, asset_id = int(row[0]), str(row[1])
        fields = _decode_fields(row[2])
        expected = choice_url(source_id, asset_id)
        if any(item.get("image_url") == expected for field in fields for item in field.get("image_choices") or ()):
            path = _ROOT / f"{asset_id}.jpg"
            if path.is_file():
                result[(source_id, asset_id)] = path
    return result


async def published_path(source_id: int, asset_id: str) -> Path | None:
    return (await _published_paths({(source_id, asset_id)})).get((source_id, asset_id))


async def all_choices_still_published(identities: set[tuple[int, str]]) -> bool:
    # One database snapshot for all selected alternatives at the dispatch boundary.
    return not identities or set(await _published_paths(identities)) == identities


async def published_choice_media(request: web.Request) -> web.FileResponse:
    from bot.repeat_personalization import public_enabled

    path = await published_path(int(request.match_info["source_id"]), request.match_info["asset_id"]) if (
        public_enabled() and re.fullmatch(r"[1-9][0-9]{0,18}", request.match_info["source_id"])
    ) else None
    if not path:
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})

async def published_trend_choice_media(request: web.Request) -> web.FileResponse:
    from bot.repeat_personalization import public_enabled

    raw_id = request.match_info["trend_id"]
    path = await published_path(-int(raw_id), request.match_info["asset_id"]) if (
        public_enabled() and re.fullmatch(r"[1-9][0-9]{0,18}", raw_id)
    ) else None
    if not path:
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
