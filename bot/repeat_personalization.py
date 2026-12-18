"""Gated personalization for repeats of ordinary publications.

The browser only receives labels and validation metadata. Source bindings and the
assembled prompt stay behind the authenticated server boundary.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlparse

from bot import db as db_backend
from bot.trend_user_fields import (
    configured_user_fields,
    normalize_user_fields_settings,
    render_trend_prompt,
    validate_trend_field_value,
)

FEATURE_FLAG = "REPEAT_PERSONALIZATION_ADMIN_PREVIEW_ENABLED"
PUBLIC_FEATURE_FLAG = "REPEAT_PERSONALIZATION_PUBLIC_ENABLED"


def public_enabled() -> bool:
    return str(os.getenv(PUBLIC_FEATURE_FLAG, "")).strip().lower() in {"1", "true", "yes", "on"}


def personalization_allowed(telegram_id: int) -> bool:
    if not isinstance(telegram_id, int) or isinstance(telegram_id, bool) or telegram_id <= 0:
        return False
    if public_enabled():
        return True
    from bot.config import config
    return admin_preview_enabled() and config.is_admin(telegram_id)

MAX_CHOICES = 12
MAX_CHOICE_LENGTH = 80


def repeat_image_mode_supported(source: Mapping[str, Any]) -> bool:
    if source.get("type", source.get("gen_type")) == "image":
        return True
    model = str(source.get("model") or "")
    request = source.get("request_data") or {}
    if isinstance(request, str):
        try:
            request = json.loads(request)
        except ValueError:
            return False
    if not isinstance(request, Mapping):
        return False
    if model in {"seedance_2", "gemini_omni_video"}:
        return True
    if model == "seedance_2_5":
        return request.get("seedance25_scenario") == "multimodal"
    if model in {"happywan", "happywan_prime"}:
        return request.get("scenario") in {"reference", "edit"} and bool(request.get("reference_image_urls"))
    if model in {"wan_3", "wan_3_prime"}:
        return request.get("scenario") in {"reference", "edit"}
    return False


def save_repeat_choice_image(raw: bytes) -> str:
    """Re-encode catalog assets outside personal reference retention."""
    import io
    from pathlib import Path

    from PIL import Image, ImageOps

    directory = Path("static/uploads/repeat-choices")
    with Image.open(io.BytesIO(raw)) as image:
        if image.width * image.height > 40_000_000:
            raise ValueError("Изображение слишком большое")
        image = ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((2048, 2048))
        directory.mkdir(parents=True, exist_ok=True)
        name = uuid.uuid4().hex + ".jpg"
        temporary = directory / (name + ".tmp")
        try:
            image.save(temporary, format="JPEG", quality=92)
            temporary.replace(directory / name)
        finally:
            temporary.unlink(missing_ok=True)
    from bot.services.media_storage import persist_upload_file

    return persist_upload_file(
        f"repeat-choices/{name}",
        directory / name,
        content_type="image/jpeg",
        cache_control="public, max-age=31536000, immutable",
    )



def _image_choices(raw: Mapping[str, Any], *, allow_happywan_choices: bool = False) -> list[dict[str, str]]:
    choices = raw.get("image_choices", [])
    if not isinstance(choices, list) or len(choices) > MAX_CHOICES:
        raise ValueError("Для параметра доступно до 12 изображений")
    from bot.services.media_input_utils import reference_source_identity

    result = []
    for item in choices:
        if not isinstance(item, Mapping):
            raise ValueError("Неверный вариант изображения")  # noqa: TRY004 - user-safe validation
        key = str(item.get("id") or "").strip()
        label = str(item.get("label") or "").strip()
        url = str(item.get("image_url") or "").strip()
        kind, path = reference_source_identity(url)
        from bot.services.happywan_repeat_choices import choice_identity

        standard = kind == "local" and bool(re.fullmatch(r"static/uploads/repeat-choices/[a-f0-9]{32}\.jpg", path))
        if (not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", key) or not label
                or len(label) > MAX_CHOICE_LENGTH or not (standard or (allow_happywan_choices and choice_identity(url)))
                or urlparse(url).scheme != "https"):
            raise ValueError("Загрузите изображение варианта через редактор публикации")
        result.append({"id": key, "label": label, "image_url": url})
    if len({item["id"] for item in result}) != len(result):
        raise ValueError("Варианты изображения не должны повторяться")
    if choices and raw.get("choices"):
        raise ValueError("Используйте изображения или текстовые варианты в одном параметре")
    return result


def repeat_image_references(fields, raw_values, *, telegram_id: int) -> list[str]:
    from bot.services.media_input_utils import (
        reference_source_identity,
        reference_upload_owner_telegram_id,
    )

    values = raw_values if isinstance(raw_values, Mapping) else {}
    result = []
    for field in fields:
        if not field.get("image_choices"):
            continue
        value = str(values.get(field["key"]) or "").strip()
        selected = next((item for item in field["image_choices"] if item["id"] == value), None)
        if selected:
            result.append(selected["image_url"])
        elif field.get("allow_custom_image") and value.startswith("upload:"):
            url = value[7:]
            kind, path = reference_source_identity(url)
            if (kind != "local" or not path.startswith("static/uploads/refs/image/")
                    or reference_upload_owner_telegram_id(url) != telegram_id
                    or urlparse(url).scheme != "https"):
                raise ValueError(f"Загрузите своё изображение для «{field['label']}»")
            result.append(url)
        else:
            raise ValueError(f"Выберите изображение для «{field['label']}»")
    return result

def admin_preview_enabled() -> bool:
    return str(os.getenv(FEATURE_FLAG, "")).strip().lower() in {
        "1", "true", "yes", "on",
    }


def _validate_image_group_labels(fields: Sequence[Mapping[str, Any]]) -> None:
    """Image roles are identified by their names, not by source prompt spans."""
    labels = [str(field.get("label") or "").strip().casefold() for field in fields]
    for index, field in enumerate(fields):
        if field.get("image_choices") and labels.count(labels[index]) > 1:
            raise ValueError("Названия групп с изображениями не должны повторяться")


def normalize_repeat_fields(raw_fields: Any, *, prompt: str, allow_happywan_choices: bool = False) -> list[dict[str, Any]]:
    if raw_fields == []:
        return []
    # An image choice is bound to an actual @ImageN reference, not to source
    # text. Ignore stale source fragments from older image-choice editors.
    # Text-only choices keep their exact original-prompt validation.
    # HappyWan catalog photo fields never consume text options. Older clients
    # can still send an IME blur update alongside the upload; prefer its
    # explicit photo catalog rather than rejecting the entire publication.
    photo_ignored = {"original_value", "choices"} if allow_happywan_choices else {"original_value"}
    raw_for_trend = [
        {key: value for key, value in item.items() if key not in photo_ignored}
        if isinstance(item, Mapping) and item.get("image_choices") else item
        for item in raw_fields
    ] if isinstance(raw_fields, list) else raw_fields
    settings = normalize_user_fields_settings(
        {"user_fields": raw_for_trend},
        prompt=str(prompt or ""),
    )
    fields = configured_user_fields(settings, prompt=str(prompt or ""))
    raw_by_key = {
        str(field.get("key") or field.get("label") or "").strip(): field
        for field in raw_for_trend or []
        if isinstance(field, Mapping)
    }
    for field in fields:
        raw = raw_by_key.get(str(field["key"]), {})
        images = _image_choices(raw, allow_happywan_choices=allow_happywan_choices)
        if images:
            if field["type"] != "text":
                raise ValueError("Изображения доступны только для текстовых параметров")
            field["image_choices"] = images
            field["allow_custom_image"] = raw.get("allow_custom_image") is True
            slot_index = raw.get("image_slot_index")
            if slot_index is not None and slot_index != "":
                if type(slot_index) is not int or slot_index < 0:
                    raise ValueError("Выберите корректное фото для параметра")
                field["image_slot_index"] = slot_index
        raw_choices = raw_by_key.get(str(field["key"]), {}).get("choices", [])
        if raw_choices in (None, ""):
            raw_choices = []
        if not isinstance(raw_choices, list) or len(raw_choices) > MAX_CHOICES:
            raise ValueError(f"Для поля «{field['label']}» можно задать не больше {MAX_CHOICES} вариантов")
        choices = [str(value or "").strip() for value in raw_choices]
        if any(not value or len(value) > MAX_CHOICE_LENGTH for value in choices):
            raise ValueError(f"Варианты поля «{field['label']}» настроены неверно")
        if len({value.casefold() for value in choices}) != len(choices):
            raise ValueError(f"Варианты поля «{field['label']}» не должны повторяться")
        if choices:
            # The author must not publish a button that the repeat validator
            # will reject (e.g. a number field containing "18 лет").
            for choice in choices:
                render_trend_prompt(
                    str(prompt or ""), {"user_fields": [field]}, {field["key"]: choice},
                )
            field["choices"] = choices
    _validate_image_group_labels(fields)
    explicit_slots = [
        field["image_slot_index"] for field in fields
        if field.get("image_choices") and "image_slot_index" in field
    ]
    if len(set(explicit_slots)) != len(explicit_slots):
        raise ValueError("Выберите разные фото для групп вариантов")
    if any(
        not str(field.get("original_value") or "").strip()
        for field in fields if not field.get("image_choices")
    ):
        raise ValueError("Укажите слова из описания, которые можно заменить")
    spans: list[list[tuple[int, int]]] = []
    for field in fields:
        if field.get("image_choices"):
            continue
        binding = str(field["original_value"]).strip()
        pattern = (
            re.compile(r"(?<![\w:.])" + re.escape(binding) + r"(?![\w:]|\.\d)", re.IGNORECASE)
            if binding.isdigit()
            else re.compile(r"(?<!\w)" + re.escape(binding) + r"(?!\w)", re.IGNORECASE)
        )
        spans.append([match.span() for match in pattern.finditer(str(prompt or ""))])
    for index, matches in enumerate(spans):
        for other_index in range(index + 1, len(spans)):
            if any(
                left_start < right_end and right_start < left_end
                for left_start, left_end in matches
                for right_start, right_end in spans[other_index]
            ):
                raise ValueError("Исходные фрагменты параметров не должны совпадать или пересекаться")
    return fields


def public_repeat_fields(fields: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [
        {key: value for key, value in dict(field).items()
         if key not in {"original_value", "image_slot_index", "_explicit_type"}}
        for field in fields
    ]


def _catalog_image_positions(slots):
    # "index" in a Wan frame slot can be zero just like image:0.
    # Use the absolute ordinal among image slots, not the per-field index.
    image_positions = [
        pos for pos, slot in enumerate(slots)
        if slot.get("kind", "image") in {"image", "images"}
    ]
    return {
        ordinal: position for ordinal, position in enumerate(image_positions)
        if slots[position].get("role") == "reference"
        and slots[position].get("binding") == "upload"
    }


def repeat_catalog_image_slot_indices(source) -> list[int]:
    """Only recipe ordinals, never links or details of the original media."""
    from bot.video_repeat_reference_contract import build_video_repeat_plan

    try:
        # Offer the underlying slots even when their source URLs are redacted
        # or unavailable for preview. Publication validates the submitted grant.
        plan = build_video_repeat_plan({
            **source, "feed_repeat_reference_selection": {"version": 1, "images": [], "videos": []},
        })
    except ValueError:
        return []
    return list(_catalog_image_positions(plan["images"])) if plan else []


def assign_catalog_image_slots(
    slots: Sequence[Mapping[str, Any]],
    fields: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Bind curated image groups to existing *replaceable* source-image positions.

    Owner's hidden source media are never reused by implication. A curated
    option replaces a specific upload slot, it is not another required upload
    or an extra provider image. In a four-photo recipe with three image groups,
    the remaining single slot accepts the visitor's face. Authors may explicitly
    map groups to source positions; older groups bind rightmost free positions
    in display order. If there are too few eligible positions, keep the previous
    append-only behavior instead of silently rewriting an unrelated recipe.
    """
    result = [dict(slot) for slot in slots]
    image_fields = [field for field in fields if field.get("image_choices")]
    if not image_fields:
        return result
    candidates = _catalog_image_positions(result)
    if len(candidates) < len(image_fields):
        if any(field.get("image_slot_index") is not None for field in image_fields):
            raise ValueError("Для выбранных вариантов не хватает заменяемых фото")
        return result
    claimed: set[int] = set()
    mappings: list[tuple[Mapping[str, Any], int]] = []
    for field in image_fields:
        explicit = field.get("image_slot_index")
        if explicit is None:
            continue
        if type(explicit) is not int or explicit not in candidates or explicit in claimed:
            raise ValueError("Группы вариантов должны заменять разные доступные фото")
        claimed.add(explicit)
        mappings.append((field, candidates[explicit]))
    free = [(ordinal, pos) for ordinal, pos in candidates.items() if ordinal not in claimed]
    automatic = [field for field in image_fields if field.get("image_slot_index") is None]
    # Reserve the leading source slots for the person's own photo(s).
    for field, (_, position) in zip(automatic, free[-len(automatic):] if automatic else []):
        mappings.append((field, position))
    for field, position in mappings:
        result[position]["binding"] = "choice"
        result[position]["choice_key"] = str(field["key"])
    return result


def validate_catalog_slots(source, fields, grant):
    if source.get("type") != "video" or not any(field.get("image_choices") for field in fields):
        return
    from bot.video_repeat_reference_contract import (
        build_video_repeat_plan,
        foreign_video_repeat_task,
    )

    candidate = {**source, "feed_repeat_reference_selection": grant}
    plan = build_video_repeat_plan(foreign_video_repeat_task(candidate))
    if plan is None:
        raise ValueError("Для этой работы не удалось подготовить повтор")
    assign_catalog_image_slots(plan["images"], fields)


async def validate_saved_catalog_slots(db, source, grant):
    """Recheck the latest groups while the publication transaction holds its parent lock."""
    if source["type"] != "video":
        return
    cursor = await db.execute(
        "SELECT fields_json FROM generation_repeat_personalization WHERE generation_id = ?",
        (int(source["id"]),),
    )
    row = await cursor.fetchone()
    if row:
        validate_catalog_slots(dict(source), _decode_fields(row["fields_json"]), grant)


def validate_repeat_scalar_value(field: Mapping[str, Any], raw_value: Any) -> str:
    """Shared scalar validation for API rendering and interactive repeat editors."""
    value = validate_trend_field_value(field, raw_value)
    choices = list(field.get("choices") or [])
    if choices and value not in choices:
        raise ValueError(f"Выберите один из вариантов поля «{field.get('label') or field.get('key')}»")
    return value


def render_repeat_base(
    source_prompt: str,
    fields: Sequence[Mapping[str, Any]],
    raw_values: Any,
    *,
    image_start_index: int = 1,
    image_indices: Sequence[int] | None = None,
) -> str:
    _validate_image_group_labels(fields)
    values = dict(raw_values) if isinstance(raw_values, Mapping) else {}
    image_index = image_start_index
    image_ordinal = 0
    image_overrides: list[tuple[str, int]] = []
    if image_indices is not None and len(image_indices) != sum(
        bool(field.get("image_choices")) for field in fields
    ):
        raise ValueError("Не удалось применить выбранные изображения. Выберите их заново")
    for field in fields:
        if field.get("image_choices"):
            value = str(values.get(field["key"]) or "")
            if not any(item["id"] == value for item in field["image_choices"]) and not (
                field.get("allow_custom_image") and value.startswith("upload:")
            ):
                raise ValueError(f"Выберите изображение для «{field['label']}»")
            selected_index = image_indices[image_ordinal] if image_indices is not None else image_index
            if type(selected_index) is not int or selected_index < 1:
                raise ValueError("Не удалось применить выбранное изображение. Выберите его заново")
            image_overrides.append((str(field["label"]), selected_index))
            image_ordinal += 1
            image_index += 1
            continue
        key = str(field["key"])
        values[key] = validate_repeat_scalar_value(field, values.get(key))
    unknown = set(values) - {str(field["key"]) for field in fields}
    if unknown:
        raise ValueError("Переданы лишние поля повтора")
    # Hide all source spans behind fresh private bindings before rendering.
    # Neither another original fragment nor a {{field}} in an inserted value
    # can be interpreted again by a later field's substitution.
    replacements = []
    private_fields = []
    private_values = {}
    source = str(source_prompt or "")
    for field in fields:
        if field.get("image_choices"):
            continue
        binding = str(field.get("original_value") or "").strip()
        pattern = (
            re.compile(r"(?<![\w:.])" + re.escape(binding) + r"(?![\w:]|\.\d)", re.IGNORECASE)
            if binding.isdigit()
            else re.compile(r"(?<!\w)" + re.escape(binding) + r"(?!\w)", re.IGNORECASE)
        )
        matches = list(pattern.finditer(source)) if binding else []
        if not matches:
            raise ValueError(f"Исходное значение поля «{field['label']}» не найдено в шаблоне")
        token = "rp" + uuid.uuid4().hex
        private_fields.append({**dict(field), "key": token, "original_value": token})
        private_values[token] = values.get(str(field["key"]), "")
        replacements.extend((match.start(), match.end(), token) for match in matches)
    masked = source
    previous_start = len(source) + 1
    for start, end, token in sorted(replacements, reverse=True):
        if end > previous_start:
            raise ValueError("Исходные фрагменты параметров не должны пересекаться")
        masked = masked[:start] + token + masked[end:]
        previous_start = start
    rendered = (
        render_trend_prompt(masked, {"user_fields": private_fields}, private_values)
        if private_fields else masked.strip()
    )
    if image_overrides:
        directives = "\n".join(
            f"- «{label}»: используйте @Image{index} как главный визуальный "
            f"референс для этой детали, замените только «{label}» в исходной сцене."
            for label, index in image_overrides
        )
        rendered = (
            f"{rendered}\n\n"
            "ПРИОРИТЕТ ПОЛЬЗОВАТЕЛЬСКИХ ИЗОБРАЖЕНИЙ: следующие референсы "
            "выбраны пользователем и имеют приоритет над описанием этих деталей "
            "в исходном промпте и на исходных изображениях. Сохраните остальных "
            "персонажей, сценарий, ракурс, освещение и движения.\n"
            f"{directives}"
        )
    return rendered.strip()


def append_repeat_images(existing: list[str], images: Sequence[str]) -> list[int]:
    """Keep provider deduplication from shifting later @ImageN bindings."""
    from bot.services.media_input_utils import reference_source_identity

    if not images:
        return []
    indices = []
    identities = []
    unique = []
    for url in existing:
        identity = reference_source_identity(url)
        if identity not in identities:
            identities.append(identity)
            unique.append(url)
    existing[:] = unique
    for url in images:
        identity = reference_source_identity(url)
        if identity not in identities:
            identities.append(identity)
            existing.append(url)
        indices.append(identities.index(identity) + 1)
    return indices


async def save_repeat_fields(
    generation_id: int,
    fields: Sequence[Mapping[str, Any]],
    *,
    actor_telegram_id: int,
) -> tuple[str, list[dict[str, Any]]]:
    return await _replace_repeat_fields(
        generation_id,
        fields,
        actor_telegram_id=actor_telegram_id,
    )


async def clear_repeat_fields(
    generation_id: int,
    *,
    actor_telegram_id: int,
) -> tuple[str, list[dict[str, Any]]]:
    """Store a revisioned empty value so a failed stale request cannot resurrect data."""

    return await _replace_repeat_fields(
        generation_id,
        [],
        actor_telegram_id=actor_telegram_id,
    )


async def _replace_repeat_fields(
    generation_id: int,
    fields: Sequence[Mapping[str, Any]],
    *,
    actor_telegram_id: int,
) -> tuple[str, list[dict[str, Any]]]:
    payload = json.dumps(
        [dict(field) for field in fields],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    write_token = uuid.uuid4().hex
    async with db_backend.connect() as db:
        await db.execute("BEGIN" if db_backend.is_postgres() else "BEGIN IMMEDIATE")
        if db_backend.is_postgres():
            # PostgreSQL's plain BEGIN does not serialize the read below. Lock
            # the stable parent row so same-generation updates observe the
            # immediately preceding committed personalization revision.
            await db.execute(
                "SELECT id FROM generation_tasks WHERE id = ? FOR UPDATE",
                (int(generation_id),),
            )
        db.row_factory = db_backend.Row
        cursor = await db.execute(
            "SELECT fields_json FROM generation_repeat_personalization WHERE generation_id = ?",
            (int(generation_id),),
        )
        row = await cursor.fetchone()
        previous_fields = _decode_fields(row["fields_json"]) if row else []
        await db.execute(
            """
            INSERT INTO generation_repeat_personalization (
                generation_id, fields_json, write_token, updated_by_telegram_id, updated_at
            ) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(generation_id) DO UPDATE SET
                fields_json = excluded.fields_json,
                write_token = excluded.write_token,
                updated_by_telegram_id = excluded.updated_by_telegram_id,
                updated_at = CURRENT_TIMESTAMP
            """,
            (int(generation_id), payload, write_token, int(actor_telegram_id)),
        )
        await db.commit()
    return write_token, previous_fields


async def restore_repeat_fields_if_current(
    generation_id: int,
    *,
    expected_token: str,
    previous_fields: Sequence[Mapping[str, Any]],
    actor_telegram_id: int,
) -> bool:
    """Compensate one failed publish without overwriting a newer concurrent edit."""

    previous = json.dumps([dict(field) for field in previous_fields], ensure_ascii=False, separators=(",", ":"))
    async with db_backend.connect() as db:
        if previous_fields:
            restore_token = uuid.uuid4().hex
            cursor = await db.execute(
                """
                UPDATE generation_repeat_personalization
                SET fields_json = ?, write_token = ?, updated_by_telegram_id = ?, updated_at = CURRENT_TIMESTAMP
                WHERE generation_id = ? AND write_token = ?
                """,
                (
                    previous,
                    restore_token,
                    int(actor_telegram_id),
                    int(generation_id),
                    str(expected_token),
                ),
            )
        else:
            cursor = await db.execute(
                "DELETE FROM generation_repeat_personalization WHERE generation_id = ? AND write_token = ?",
                (int(generation_id), str(expected_token)),
            )
        await db.commit()
        return bool(cursor.rowcount)


def _decode_fields(raw: Any) -> list[dict[str, Any]]:
    try:
        value = json.loads(str(raw or "[]"))
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
    if not isinstance(value, list):
        return []
    try:
        fields = configured_user_fields({"user_fields": value})
        choices_by_key = {
            str(field.get("key") or ""): list(field.get("choices") or [])
            for field in value
            if isinstance(field, Mapping)
        }
        for field in fields:
            choices = choices_by_key.get(str(field["key"]), [])
            if choices:
                field["choices"] = choices
            raw = next((item for item in value if isinstance(item, Mapping) and item.get("key") == field["key"]), {})
            images = _image_choices(raw, allow_happywan_choices=True)
            if images:
                # Previously stored image-choice bindings are no longer source-text matches.
                field.pop("original_value", None)
                field["image_choices"] = images
                field["allow_custom_image"] = raw.get("allow_custom_image") is True
                slot_index = raw.get("image_slot_index")
                if type(slot_index) is int and slot_index >= 0:
                    field["image_slot_index"] = slot_index
        return fields
    except ValueError:
        return []


async def get_repeat_fields(generation_id: int) -> list[dict[str, Any]]:
    values = await get_repeat_fields_many([generation_id])
    return values.get(int(generation_id), [])


async def get_repeat_fields_many(
    generation_ids: Sequence[int],
) -> dict[int, list[dict[str, Any]]]:
    ids = list(dict.fromkeys(int(value) for value in generation_ids if int(value) > 0))
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    async with db_backend.connect() as db:
        db.row_factory = db_backend.Row
        cursor = await db.execute(
            "SELECT generation_id, fields_json FROM generation_repeat_personalization "
            f"WHERE generation_id IN ({placeholders})",
            tuple(ids),
        )
        rows = await cursor.fetchall()
    result: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        fields = _decode_fields(row["fields_json"])
        if fields:
            result[int(row["generation_id"])] = fields
    return result
