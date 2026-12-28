from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any

from aiohttp import web

from bot import db as db_backend
from bot.config import config
from bot.database import get_prompt_by_id
from bot.trend_photo_slot_captions import (
    apply_typed_captions,
    apply_wan_captions,
    typed_targets,
    wan_targets,
)

logger = logging.getLogger(__name__)

_TREND_TAG = "trend"
_MAX_PROMPT_LENGTH = 30_000
_ALLOWED_VIDEO_EXTENSIONS = (".mp4", ".webm", ".mov", ".m4v")
_ALLOWED_IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".avif", ".heic", ".heif")


def _is_trend(prompt: dict[str, Any] | None) -> bool:
    if not prompt:
        return False
    return any(
        str(tag or "").strip().lower() == _TREND_TAG
        for tag in list(prompt.get("tags") or [])
    )


def _validate_preview_url(value: Any) -> str:
    url = str(value or "").strip()
    if not url:
        raise ValueError("Загрузите фото или видео для превью")
    lowered = url.lower()
    if lowered.startswith(("blob:", "data:", "file:")):
        raise ValueError("Дождитесь окончания загрузки превью")
    if not url.startswith(("/uploads/", "http://", "https://")):
        raise ValueError("Некорректная ссылка превью")
    return url


def _validate_preview_kind(value: Any, preview_url: str) -> str:
    kind = str(value or "").strip().lower()
    if kind not in {"image", "video"}:
        path = preview_url.lower().split("?", 1)[0].split("#", 1)[0]
        if path.endswith(_ALLOWED_VIDEO_EXTENSIONS):
            return "video"
        if path.endswith(_ALLOWED_IMAGE_EXTENSIONS):
            return "image"
        raise ValueError("Укажите тип превью: image или video")
    return kind


async def miniapp_admin_update_trend_preview(request: web.Request) -> web.Response:
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise TypeError("Некорректный запрос")

        from bot import miniapp as miniapp_module

        telegram_id, _context = await miniapp_module._get_user_context(
            request.app,
            str(body.get("init_data") or ""),
            body.get("start_param_fallback"),
        )
        if not config.is_admin(telegram_id):
            return web.json_response({"ok": False, "error": "Нет доступа"}, status=403)

        raw_prompt_id = body.get("prompt_id")
        if not str(raw_prompt_id or "").isdigit():
            return web.json_response({"ok": False, "error": "Тренд не найден"}, status=404)
        prompt_id = int(raw_prompt_id)
        prompt = await get_prompt_by_id(prompt_id)
        if not _is_trend(prompt):
            return web.json_response({"ok": False, "error": "Тренд не найден"}, status=404)

        preview_url = _validate_preview_url(body.get("preview_url"))
        preview_kind = _validate_preview_kind(body.get("preview_kind"), preview_url)
        generation_settings = dict(prompt.get("generation_settings") or {})
        generation_settings["preview_type"] = preview_kind

        async with db_backend.connect() as db:
            await db.execute(
                """
                UPDATE user_prompts
                SET preview_url = ?,
                    generation_settings = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (
                    preview_url,
                    json.dumps(generation_settings, ensure_ascii=False),
                    prompt_id,
                ),
            )
            await db.commit()

        updated = await get_prompt_by_id(prompt_id)
        logger.info(
            "Trend preview updated: prompt_id=%s kind=%s admin=%s",
            prompt_id,
            preview_kind,
            telegram_id,
        )
        return web.json_response(
            {
                "ok": True,
                "prompt": updated,
                "preview_kind": preview_kind,
            }
        )
    except (TypeError, ValueError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)
    except Exception:
        logger.exception("Mini App trend preview update failed")
        return web.json_response(
            {"ok": False, "error": "Не удалось обновить превью тренда"},
            status=500,
        )


def setup_trend_preview_admin_routes(app: web.Application, miniapp_root: str) -> None:
    root = str(miniapp_root or "/mini-app").rstrip("/") or "/mini-app"
    app.router.add_post(f"{root}/api/admin/trends/content", miniapp_admin_trend_content)
    app.router.add_post(
        f"{root}/api/admin/trends/preview",
        miniapp_admin_update_trend_preview,
    )


def _content_revision(prompt: dict[str, Any], recipe_raw: str | None = None, slots_raw: str | None = None) -> str:
    fields = [prompt.get("title"), prompt.get("prompt_text"), prompt.get("model"), prompt.get("generation_settings"), slots_raw]
    if recipe_raw is not None:
        fields.append(recipe_raw)
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _has_happywan_recipe(prompt: dict[str, Any]) -> bool:
    settings = prompt.get("generation_settings") or {}
    return (settings.get("wan3_recipe_version") == 1
            and not settings.get("genjutsu_recipe_id")
            and prompt.get("model") in {"happywan", "happywan_prime"})


async def _load_editable_recipe(prompt: dict[str, Any]) -> tuple[str | None, dict | None]:
    from bot.services.wan3_models import HAPPYWAN_MODELS, WAN3_MODELS

    settings = prompt.get("generation_settings") or {}
    if (settings.get("wan3_recipe_version") != 1 or settings.get("genjutsu_recipe_id")
            or prompt.get("model") not in (*WAN3_MODELS, *HAPPYWAN_MODELS)):
        return None, None
    async with db_backend.connect() as db:
        row = await (await db.execute(
            "SELECT recipe_json FROM wan3_prime_trend_recipes WHERE trend_id = ?", (prompt["id"],),
        )).fetchone()
    if not row or not isinstance(row[0], str):
        return None, None
    try:
        recipe = json.loads(row[0])
    except ValueError:
        return None, None
    if (not isinstance(recipe, dict) or recipe.get("model") != prompt["model"]
            or not isinstance(recipe.get("prompt"), str)):
        return None, None
    return row[0], recipe


async def _caption_snapshot(prompt: dict[str, Any]):
    async with db_backend.connect() as db:
        row = await (await db.execute("SELECT generation_settings FROM user_prompts WHERE id = ?", (prompt["id"],))).fetchone()
        settings_raw = row[0] if row else None
        slots_raw = None
        if (prompt.get("generation_settings") or {}).get("wan3_recipe_version") == 1:
            row = await (await db.execute("SELECT slots_json FROM wan3_prime_trend_recipes WHERE trend_id = ?", (prompt["id"],))).fetchone()
            slots_raw = row[0] if row else None
    try:
        slots = json.loads(slots_raw) if slots_raw is not None else None
        settings = json.loads(settings_raw) if settings_raw else {}
    except ValueError as exc:
        raise ValueError("Настройки тренда повреждены; не удалось открыть редактор.") from exc
    if (slots is not None and (not isinstance(slots, list) or any(not isinstance(slot, dict) for slot in slots))) or not isinstance(settings, dict):
        raise ValueError("Настройки тренда повреждены; не удалось открыть редактор.")
    return settings_raw, settings, slots_raw, slots


def _caption_targets(prompt, slots):
    settings = prompt.get("generation_settings") or {}
    if slots is not None:
        return wan_targets(slots)
    if settings.get("wan3_recipe_version") or settings.get("genjutsu_recipe_id"):
        return []
    return typed_targets(settings, allow_count_only=settings.get("kind") == "image")


def _content_payload(
    prompt: dict[str, Any], recipe_raw: str | None = None, recipe: dict | None = None,
    slots_raw: str | None = None, slots: list[dict] | None = None,
) -> dict[str, Any]:
    settings = prompt.get("generation_settings") or {}
    separate_recipe = bool(settings.get("genjutsu_recipe_id") or settings.get("wan3_recipe_version"))
    from bot.trend_model_edit import model_choices

    model_label, options = model_choices(prompt, recipe)
    edit_recipe_text = recipe is not None and _has_happywan_recipe(prompt)
    return {
        "id": prompt["id"], "title": prompt["title"],
        "model": prompt.get("model"), "model_label": model_label,
        "model_options": [option for _, _, option in options.values()],
        "prompt_text": recipe["prompt"] if edit_recipe_text else "" if separate_recipe else prompt["prompt_text"],
        "prompt_editable": edit_recipe_text or not separate_recipe,
        "prompt_max_length": _prompt_limit(prompt),
        "photo_slots": _caption_targets(prompt, slots),
        "revision": _content_revision(prompt, recipe_raw, slots_raw),
    }


def _prompt_limit(prompt: dict[str, Any]) -> int:
    from bot.seedance_trend_recipe import _PROMPT_LIMITS

    if _has_happywan_recipe(prompt):
        from bot.services.happywan_contract import HAPPYWAN_MAX_PROMPT_LENGTH

        return HAPPYWAN_MAX_PROMPT_LENGTH
    return _PROMPT_LIMITS.get(str(prompt.get("model") or ""), _MAX_PROMPT_LENGTH)


def _audit_content(
    prompt: dict[str, Any], recipe_raw: str | None = None, recipe: dict | None = None,
    slots_raw: str | None = None,
) -> dict[str, Any]:
    text = recipe["prompt"] if recipe is not None else str(prompt.get("prompt_text") or "")
    return {"title": prompt.get("title"), "model": prompt.get("model"), "revision": _content_revision(prompt, recipe_raw, slots_raw),
            "prompt_sha256": hashlib.sha256(text.encode()).hexdigest(), "prompt_length": len(text)}


def _validate_content_prompt(prompt: dict[str, Any], text: str) -> None:
    from bot.seedance_trend_recipe import _PROMPT_LIMITS, _mentioned_tags
    from bot.trend_user_fields import normalize_user_fields_settings

    model = str(prompt.get("model") or "")
    if not text:
        raise ValueError("Промпт не должен быть пустым")
    limit = _prompt_limit(prompt)
    if limit and len(text) > limit:
        raise ValueError(f"Промпт должен быть не длиннее {limit} символов")
    original = str(prompt.get("prompt_text") or "")
    if model in _PROMPT_LIMITS and _mentioned_tags(text) != _mentioned_tags(original):
        raise ValueError("Сохраните ссылки на референсы @Image, @Video и @Audio")
    if _has_happywan_recipe(prompt):
        def references(value):
            return _mentioned_tags(value) | {
                f"{kind.title()}{int(index)}"
                for kind, index in re.findall(r"(?<![\w@])@?(Image|Video|Audio)\s*(\d+)\b", value, re.IGNORECASE)
            }

        if references(text) != references(original):
            raise ValueError("Сохраните ссылки на референсы @Image, @Video и @Audio")
    if set(re.findall(r"{{(.*?)}}", text)) != set(re.findall(r"{{(.*?)}}", original)):
        raise ValueError("Сохраните переменные шаблона в двойных фигурных скобках")
    normalize_user_fields_settings(prompt.get("generation_settings"), prompt=text)


async def miniapp_admin_trend_content(request: web.Request) -> web.Response:
    """Private editor; never send the recipe to the public catalog."""
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise TypeError("Некорректный запрос")
        from bot import miniapp as miniapp_module

        telegram_id, _ = await miniapp_module._get_user_context(
            request.app, str(body.get("init_data") or ""), body.get("start_param_fallback"),
        )
        if not config.is_admin(telegram_id):
            return web.json_response({"ok": False, "error": "Нет доступа"}, status=403)
        prompt_id = body.get("prompt_id")
        if not str(prompt_id or "").isdigit():
            raise ValueError("Некорректный тренд")
        prompt_id = int(prompt_id)
        prompt = await get_prompt_by_id(prompt_id)
        if not _is_trend(prompt):
            return web.json_response({"ok": False, "error": "Тренд не найден"}, status=404)
        recipe_raw, recipe = await _load_editable_recipe(prompt)
        settings_raw, settings, slots_raw, slots = await _caption_snapshot(prompt)
        prompt = {**prompt, "generation_settings": settings}
        content = _content_payload(prompt, recipe_raw, recipe, slots_raw, slots)
        operation = body.get("op", "get")
        if operation == "update":
            conflict = {"ok": False, "error": "Тренд уже изменён. Откройте редактор заново."}
            if body.get("revision") != content["revision"]:
                return web.json_response(conflict, status=409)
            title = body.get("title")
            old_text = recipe["prompt"] if recipe is not None else prompt["prompt_text"]
            text = body.get("prompt_text", old_text)
            if not isinstance(title, str) or not title.strip() or len(title.strip()) > 80:
                raise ValueError("Название должно содержать от 1 до 80 символов")
            if not isinstance(text, str):
                raise ValueError("Некорректный промпт")
            text = text.strip() if "prompt_text" in body else old_text
            if text != old_text:
                if not content["prompt_editable"]:
                    raise ValueError("Промпт этого тренда редактируется в исходном рецепте")
                _validate_content_prompt({**prompt, "prompt_text": old_text}, text)
            from bot import trend_catalog_audit as audit

            model = body.get("model", prompt.get("model"))
            if "model" in body and not isinstance(model, str):
                raise ValueError("Некорректная модель")
            changing_model = model != prompt.get("model")
            updated_recipe = recipe
            updated_raw = recipe_raw
            public_text = text if recipe is None else prompt["prompt_text"]
            updated_settings = settings
            updated_settings_raw = settings_raw
            updated_slots = slots
            updated_slots_raw = slots_raw
            if "photo_slot_labels" in body:
                if slots is not None:
                    updated_slots = apply_wan_captions(slots, body["photo_slot_labels"])
                    if updated_slots != slots:
                        updated_slots_raw = json.dumps(updated_slots, ensure_ascii=False, sort_keys=True)
                else:
                    if not content["photo_slots"] and body["photo_slot_labels"]:
                        raise ValueError("У тренда нет заменяемых фото для подписи")
                    updated_settings = apply_typed_captions(settings, body["photo_slot_labels"], allow_count_only=settings.get("kind") == "image")
                    if updated_settings != settings:
                        updated_settings_raw = json.dumps(updated_settings, ensure_ascii=False)
            if changing_model:
                from bot.trend_model_edit import (
                    model_choices,
                    validate_curated_model_change,
                )

                _, options = model_choices({**prompt, "generation_settings": updated_settings}, recipe)
                choice = options.get(model)
                if choice is None:
                    raise ValueError("Модель несовместима с рецептом или недоступна. Выберите другую модель.")
                updated_settings, updated_recipe, _ = choice
                version = settings.get("model_edit_version", 0)
                if type(version) is not int or version < 0:
                    raise ValueError("Повреждена версия модели тренда")
                updated_settings["model_edit_version"] = version + 1
                updated_settings_raw = json.dumps(updated_settings, ensure_ascii=False)
                if recipe is not None and updated_recipe is not None:
                    await validate_curated_model_change(
                        prompt, recipe, {**updated_recipe, "prompt": text}, expected_slots_raw=slots_raw,
                    )
                _validate_content_prompt({**prompt, "model": model, "generation_settings": updated_settings,
                                          "prompt_text": old_text}, text)
            updated_prompt = {**prompt, "title": title.strip(), "prompt_text": public_text, "model": model,
                              "generation_settings": updated_settings}
            async with db_backend.connect() as db:
                await audit.ensure_schema(db)
                if recipe is not None:
                    # Lock and compare the recipe before the catalog row; the
                    # existing repeat verifier locks in this order as well.
                    if text != old_text or changing_model:
                        updated_recipe = {**updated_recipe, "prompt": text}
                        updated_raw = json.dumps(updated_recipe, ensure_ascii=False, sort_keys=True)
                    recipe_update = await db.execute(
                        "UPDATE wan3_prime_trend_recipes SET recipe_json = ?, "
                        "updated_at = CASE WHEN recipe_json <> ? THEN CURRENT_TIMESTAMP ELSE updated_at END "
                        "WHERE trend_id = ? AND recipe_json = ?",
                        (updated_raw, updated_raw, prompt_id, recipe_raw),
                    )
                    if recipe_update.rowcount != 1:
                        await db.rollback()
                        return web.json_response(conflict, status=409)
                if slots_raw is not None:
                    slot_update = await db.execute(
                        "UPDATE wan3_prime_trend_recipes SET slots_json = ?, "
                        "updated_at = CASE WHEN slots_json <> ? THEN CURRENT_TIMESTAMP ELSE updated_at END "
                        "WHERE trend_id = ? AND slots_json = ?",
                        (updated_slots_raw, updated_slots_raw, prompt_id, slots_raw),
                    )
                    if slot_update.rowcount != 1:
                        await db.rollback()
                        return web.json_response(conflict, status=409)
                cursor = await db.execute(
                    "UPDATE user_prompts SET title = ?, prompt_text = ?, model = ?, generation_settings = ?, updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = ? AND title = ? AND prompt_text = ? AND COALESCE(model, '') = ? "
                    "AND COALESCE(generation_settings, '') = COALESCE(?, '')",
                    (title.strip(), public_text, model, updated_settings_raw, prompt_id, prompt["title"], prompt["prompt_text"], prompt.get("model") or "", settings_raw),
                )
                if cursor.rowcount != 1:
                    await db.rollback()
                    return web.json_response(conflict, status=409)
                await audit.append(db, actor_id=telegram_id, action="content_edit", trend_id=prompt_id,
                                   before=_audit_content(prompt, recipe_raw, recipe, slots_raw),
                                   after=_audit_content(updated_prompt, updated_raw, updated_recipe, updated_slots_raw))
                await db.commit()
            logger.info("Trend content updated: prompt_id=%s admin=%s prompt_changed=%s captions_changed=%s model_before=%s model_after=%s",
                        prompt_id, telegram_id, text != old_text, slots != updated_slots or settings != updated_settings,
                        prompt.get("model"), model)
            content = _content_payload(updated_prompt, updated_raw, updated_recipe, updated_slots_raw, updated_slots)
        elif operation != "get":
            raise ValueError("Неизвестная операция")
        return web.json_response({"ok": True, "content": content}, headers={"Cache-Control": "no-store"})
    except (TypeError, ValueError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)
    except Exception:
        logger.exception("Mini App trend content editor failed")
        return web.json_response({"ok": False, "error": "Не удалось сохранить тренд"}, status=500)
