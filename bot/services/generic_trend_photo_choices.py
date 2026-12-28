"""Private photo presets for ordinary image and image-to-video trends.

The curated Wan and Seedance recipes retain their own typed reference compiler.
Ordinary trends use a bounded, ordered image-only plan with explicit authorization
for selected catalog assets and separately verified viewer uploads.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from copy import deepcopy
from typing import Any

from bot import database
from bot import db as db_backend
from bot.repeat_personalization import _image_choices, render_repeat_base
from bot.services.happywan_repeat_choices import (
    all_choices_still_published,
    attach_trend_choices,
    choice_identity,
    manual_trend_fields,
)
from bot.services.media_input_utils import (
    is_local_upload_source,
    reference_source_identity,
    reference_upload_owner_telegram_id,
)
from bot.trend_user_fields import MAX_USER_FIELDS, normalize_user_fields_settings

VERSION = "generic_photo_choices_version"
DRAFT_FIELDS = "generic_photo_choice_fields"
DRAFT_COUNT = "generic_photo_reference_count"
FINGERPRINT = "_generic_photo_choice_publication_key"
SPECIAL_MODELS = frozenset({"wan_3", "wan_3_prime", "happywan", "happywan_prime",
                            "seedance_2", "seedance_2_5", "genjutsu"})
MAX_SLOTS = 12


def has_draft(settings: Any) -> bool:
    return isinstance(settings, Mapping) and any(k in settings for k in (DRAFT_FIELDS, DRAFT_COUNT, VERSION, FINGERPRINT))


def active(settings: Mapping[str, Any]) -> bool:
    return type(settings.get(VERSION)) is int and settings[VERSION] == 1


def max_slots(model: str, kind: str) -> int:
    from bot import miniapp

    if model in SPECIAL_MODELS:
        return 0
    if kind == "image":
        meta = next((item for item in miniapp.available_image_models(include_hidden=True)
                     if item["id"] == model), None)
        return min(MAX_SLOTS, max(0, int((meta or {}).get("max_references") or 0)))
    if kind == "video":
        meta = miniapp._find_video_model_meta(model)
        if meta and "imgtxt" in meta.get("supports", ()):
            # Identical to the ordinary video trend launch contract: primary
            # image plus the advertised number of extra image references.
            return min(MAX_SLOTS, max(1, int(meta.get("max_image_references") or 0) + 1))
    return 0


def publication_settings(settings, *, model: str, prompt: str, trend_id: int) -> tuple[dict, list[dict]]:
    if (not isinstance(settings, Mapping) or settings.get("model") != model
            or settings.get("user_input", "photo") != "photo"
            or any(k in settings for k in (VERSION, FINGERPRINT, "reference_slots", "reference_count",
                                           "reference_contract", "wan3_recipe", "genjutsu_recipe_id", "automatic_hidden_references"))):
        raise ValueError("Неверные настройки вариантов фото.")
    kind = settings.get("kind")
    if kind == "video" and settings.get("scenario") != "imgtxt":
        raise ValueError("Выберите режим видео по фото.")
    count = settings.get(DRAFT_COUNT)
    if type(count) is not int or not 1 <= count <= max_slots(model, kind):
        raise ValueError("Количество фото не поддерживается выбранной моделью.")
    raw_fields = settings.get(DRAFT_FIELDS)
    if (not isinstance(raw_fields, list) or not raw_fields
            or any(not isinstance(field, dict) or not field.get("image_choices") for field in raw_fields)):
        raise ValueError("Добавьте варианты фото для заменяемого слота.")
    fields = manual_trend_fields(raw_fields, prompt=prompt, trend_id=trend_id)
    result = normalize_user_fields_settings({k: deepcopy(v) for k, v in settings.items()
                                            if k not in (DRAFT_FIELDS, DRAFT_COUNT)}, prompt=prompt)
    scalar_fields = result.get("user_fields") or []
    if len(fields) + len(scalar_fields) > MAX_USER_FIELDS:
        raise ValueError("Всего можно добавить не более шести параметров.")
    slots = [{"media_type": "image", "position": i + 1, "label": f"Фото {i + 1}"}
             for i in range(count)]
    seen_assets = set()
    seen_positions = set()
    seen_keys = {str(f["key"]).casefold() for f in scalar_fields}
    for field in fields:
        index = field.get("image_slot_index")
        key = str(field["key"]).casefold()
        if type(index) is not int or not 0 <= index < count or index in seen_positions or key in seen_keys:
            raise ValueError("Выберите отдельный заменяемый слот для каждой группы.")
        seen_positions.add(index)
        seen_keys.add(key)
        for choice in field["image_choices"]:
            identity = choice_identity(choice["image_url"])
            if not identity or identity[0] != -trend_id or identity in seen_assets:
                raise ValueError("Загрузите отдельное изображение для каждого варианта.")
            seen_assets.add(identity)
        slots[index].update(label=field["label"], image_choices=field["image_choices"],
                            allow_custom_image=True)
    result.update({VERSION: 1, "reference_count": count, "reference_slots": slots})
    return result, fields


async def publish_trend(actor, *, model: str, prompt: str, settings: dict,
                        title: str, description: str, preview_url: str):
    """Atomically publish a prompt and consume the author's private drafts."""
    if not actor.is_admin:
        raise PermissionError("Тренды может публиковать только администратор.")
    if not title.strip() or not preview_url.strip() or not prompt.strip():
        raise ValueError("Заполните название, preview и промпт тренда.")
    validated, fields = publication_settings(settings, model=model, prompt=prompt, trend_id=1)
    fingerprint = hashlib.sha256(json.dumps(
        {"owner": actor.user_id, "model": model, "prompt": prompt, "settings": validated,
         "title": title.strip(), "description": description.strip(), "preview_url": preview_url},
        sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    ).encode()).hexdigest()
    first_asset = choice_identity(fields[0]["image_choices"][0]["image_url"])[1]
    from bot.services.wan3_prime_storage import wan3_prime_storage
    from bot.services.wan3_prime_storage_policy import lock_storage
    from bot.services.wan3_prime_trends import init_trend_schema

    await wan3_prime_storage.init_schema()
    await init_trend_schema()
    async with db_backend.connect(database.DATABASE_PATH) as db:
        db.row_factory = db_backend.Row
        await lock_storage(db)
        existing = await (await db.execute(
            "SELECT p.id, p.generation_settings FROM generic_trend_choice_uploads a "
            "JOIN user_prompts p ON p.id = a.trend_id WHERE a.asset_path = ? AND p.author_id = ?",
            (first_asset, actor.user_id),
        )).fetchone()
        if existing and json.loads(existing["generation_settings"]).get(FINGERPRINT) == fingerprint:
            await db.commit()
            return await database.get_prompt_by_id(int(existing["id"]))
        tags = ["trend", "trend-video"] if validated["kind"] == "video" else ["trend"]
        # Insert the pending row without raw draft tokens; the actual published
        # URLs are allocated only once its durable trend ID is known.
        cursor = await db.execute(
            """INSERT INTO user_prompts
               (author_id, title, description, category, prompt_text, preview_url, model,
                tags, generation_settings, is_public, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, '{}', 0, 'pending')""",
            (actor.user_id, title.strip()[:60], description.strip()[:200],
             "video" if validated["kind"] == "video" else "photo", prompt, preview_url, model,
             json.dumps(tags, ensure_ascii=False)),
        )
        trend_id = int(cursor.lastrowid)
        final, fields = publication_settings(settings, model=model, prompt=prompt, trend_id=trend_id)
        final[FINGERPRINT] = fingerprint
        if len(json.dumps(final, ensure_ascii=False).encode("utf-8")) > 64_000:
            raise ValueError("Слишком большой набор вариантов фото.")
        await attach_trend_choices(db, trend_id=trend_id, owner_telegram_id=actor.telegram_id,
                                   fields=fields, generic=True)
        await db.execute("UPDATE user_prompts SET generation_settings = ?, status = 'approved', is_public = 1 WHERE id = ?",
                         (json.dumps(final, ensure_ascii=False), trend_id))
        await db.commit()
    published = await database.get_prompt_by_id(trend_id)
    if published:
        from bot.services.trend_catalog_live_video import (
            schedule_published_live_preview,
        )
        from bot.services.trend_catalog_publish_thumbnail import (
            ensure_published_trend_poster,
        )

        await ensure_published_trend_poster(published)
        schedule_published_live_preview(published)
    return published


def public_slot_choices(slot: Mapping[str, Any], trend_id: int) -> dict:
    if slot.get("media_type") != "image" or not slot.get("image_choices"):
        return {}
    options = _image_choices(slot, allow_happywan_choices=True)
    if any(not (identity := choice_identity(option["image_url"])) or identity[0] != -trend_id
           for option in options):
        raise ValueError("Варианты фото недоступны.")
    return {"image_choices": options, "allow_custom_image": slot.get("allow_custom_image") is True}


def ordered_selection(settings: Mapping[str, Any], trend_id: int, urls: Sequence[str],
                      typed: Sequence[Mapping[str, Any]]) -> tuple[tuple[str, ...], set[str], list[dict], dict]:
    slots = settings.get("reference_slots")
    count = settings.get("reference_count")
    if (not active(settings) or type(count) is not int or not 1 <= count <= MAX_SLOTS
            or not isinstance(slots, list) or len(slots) != count or len(urls) != count):
        raise ValueError("Заполните все фото-слоты тренда.")
    if typed and (len(typed) != count or any(
        item.get("media_type") != "image" or item.get("position") != index or item.get("url") != urls[index-1]
        for index, item in enumerate(typed, 1)
    )):
        raise ValueError("Порядок фото не совпадает с рецептом тренда.")
    if len({reference_source_identity(url) for url in urls}) != count:
        raise ValueError("Выберите разные фото для каждого слота.")
    catalog = set()
    selected_fields = []
    values = {}
    configured = 0
    for index, (slot, url) in enumerate(zip(slots, urls, strict=True), 1):
        if not isinstance(slot, Mapping) or slot.get("media_type") != "image" or slot.get("position") != index:
            raise ValueError("Неверный фото-слот тренда.")
        options = public_slot_choices(slot, trend_id)
        if options:
            configured += 1
            key = f"photo_choice_{index}"
            selected = next((item for item in options["image_choices"] if item["image_url"] == url), None)
            if selected:
                catalog.add(url)
                values[key] = selected["id"]
            elif options["allow_custom_image"] and not choice_identity(url):
                values[key] = f"upload:{url}"
            else:
                raise ValueError("Выберите вариант для указанного фото-слота.")
            selected_fields.append({"key": key, "label": slot["label"], **options, "image_slot_index": index - 1})
        elif choice_identity(url):
            raise ValueError("В этом фото-слоте нет такого варианта.")
    if not configured:
        raise ValueError("Варианты фото не настроены.")
    return tuple(urls), catalog, selected_fields, values


def render_photo_choices(prompt: str, settings: Mapping[str, Any], trend_id: int,
                         urls: Sequence[str], typed: Sequence[Mapping[str, Any]]) -> str:
    _, _, fields, values = ordered_selection(settings, trend_id, urls, typed)
    return render_repeat_base(prompt, fields, values, image_indices=[f["image_slot_index"] + 1 for f in fields])


async def verify_selection(trend, telegram_id: int) -> set[str]:
    urls, catalog, _, _ = ordered_selection(trend.settings, trend.trend_id, trend.reference_urls,
                                           trend.user_reference_inputs)
    if not await all_choices_still_published({choice_identity(url) for url in catalog}):
        raise ValueError("Варианты тренда изменились. Откройте тренд заново.")
    for url in urls:
        if url in catalog:
            continue
        kind, path = reference_source_identity(url)
        if (not is_local_upload_source(url) or kind != "local" or not path.startswith("static/uploads/refs/image/")
                or reference_upload_owner_telegram_id(url) != int(telegram_id)):
            raise ValueError("Загрузите собственное фото в заменяемый слот.")
    return catalog
