"""Compatible model changes for the private published-trend editor.

Never create a new generation or reinterpret a private reference plan. The
existing public IDs, private bindings and user fields remain authoritative.
"""
from __future__ import annotations

from copy import deepcopy

from bot.seedance_trend_recipe import REFERENCE_CONTRACT, SUPPORTED_MODELS
from bot.services.generic_trend_photo_choices import SPECIAL_MODELS
from bot.services.wan3_models import HAPPYWAN_MODELS, WAN3_MODELS

_CURATED = frozenset(WAN3_MODELS) | frozenset(HAPPYWAN_MODELS)
_BANANA_QUALITIES = {"banana_pro", "banana_2", "banana_2_classic", "banana_3"}


def _counts(settings: dict) -> dict[str, int]:
    counts = {"image": 0, "video": 0, "audio": 0}
    slots = settings.get("reference_slots")
    if slots:
        if not isinstance(slots, list):
            raise ValueError("Повреждены места референсов")
        for slot in slots:
            if not isinstance(slot, dict) or slot.get("media_type") not in counts:
                raise ValueError("Неизвестный тип референса")
            counts[slot["media_type"]] += 1
    else:
        count = settings.get("reference_count", 1)
        if type(count) is not int or count < 0:
            raise ValueError("Некорректное количество референсов")
        counts["image"] = count
    for kind in counts:
        # Seedance's typed slots describe only replaceable media; its fixed
        # assets are separate, authoritative counts, not entries in the list.
        fixed = settings.get(f"fixed_{kind}_reference_count", 0)
        if type(fixed) is not int or fixed < 0:
            raise ValueError("Некорректное количество закреплённых референсов")
        counts[kind] += fixed
    return counts


def _pick(value, choices, *, default=None):
    if not choices:
        return value if value is not None else default
    return value if value in choices else (default if default in choices else choices[0])


def _catalog(kind: str) -> list[dict]:
    from bot import miniapp

    if kind == "image":
        return list(miniapp.available_image_models())
    if kind == "video":
        from bot.handlers import generation, seedance_25_public_release
        from bot.services.happywan_preview import happywan_catalog_entries
        from bot.services.preset_manager import preset_manager

        models = [meta for meta in miniapp.VIDEO_MODELS if meta["id"] not in HAPPYWAN_MODELS]
        if getattr(generation, "_seedance_25_public_release_installed", False):
            entry = seedance_25_public_release._public_model_meta(tariff="standard")
            models = [meta for meta in models if meta["id"] != entry["id"]] + [entry]
        try:
            models.extend(happywan_catalog_entries(preset_manager.get_price_config(), is_admin=False))
        except (TypeError, ValueError):
            # A malformed optional tariff must not break ordinary trend edits.
            models = [meta for meta in models if meta["id"] not in HAPPYWAN_MODELS]
        return models
    return []


def _ordinary_settings(prompt: dict, settings: dict, meta: dict) -> dict:
    source, target = prompt["model"], meta["id"]
    kind = settings["kind"]
    if settings.get("model", source) != source:
        raise ValueError("Модель и рецепт не совпадают")
    if settings.get("genjutsu_recipe_id") or settings.get("wan3_recipe_version"):
        raise ValueError("Для этого тренда нужен отдельный редактор рецепта")
    if settings.get("user_input", "photo") != "photo":
        raise ValueError("Модель не подходит для фото-референсов")
    counts = _counts(settings)
    result = {**deepcopy(settings), "model": target}

    if kind == "image":
        if source in SPECIAL_MODELS or target in SPECIAL_MODELS or settings.get("reference_contract"):
            raise ValueError("Несовместимый рецепт")
        if counts["video"] or counts["audio"] or not 1 <= counts["image"] <= int(meta.get("max_references") or 0):
            raise ValueError("Модель не поддерживает количество референсов")
        if settings.get("count", 1) != 1:
            raise ValueError("Тренд должен запускать одну генерацию")
        qualities = ["1K", "2K", "4K"] if target in _BANANA_QUALITIES else list(meta.get("qualities") or ["basic"])
        result["quality"] = _pick(settings.get("quality"), qualities, default="2K")
        if not meta.get("ratios"):
            raise ValueError("Нет поддерживаемого формата")
        result["ratio"] = _pick(settings.get("ratio"), meta["ratios"])
        if not result["ratio"]:
            raise ValueError("Нет поддерживаемого формата")
        return result

    private_seedance = settings.get("reference_contract") == REFERENCE_CONTRACT
    if private_seedance:
        from bot.video_reference_policy import (
            get_max_audio_references,
            get_max_video_image_references,
            get_max_video_references,
        )
        if source not in SUPPORTED_MODELS or target not in SUPPORTED_MODELS or settings.get("seedance25_video_editing"):
            raise ValueError("Приватный рецепт Seedance нельзя перенести в другую схему")
        limits = {"image": get_max_video_image_references(target), "video": get_max_video_references(target),
                  "audio": get_max_audio_references(target)}
        if not counts["image"] or any(counts[key] > limits[key] for key in counts):
            raise ValueError("Модель не поддерживает состав референсов")
        if settings.get("seedance25_identity_transfer"):
            raise ValueError("Для переноса личности нужен исходный рецепт")
        if target == "seedance_2" and (settings.get("generate_audio") is False
                or settings.get("return_last_frame") or settings.get("web_search")
                or settings.get("output_format", "mp4") != "mp4"):
            raise ValueError("Выбранная модель не поддерживает параметры исходного рецепта")
    else:
        if (settings.get("reference_contract") or source in _CURATED or target in _CURATED
                or source == "genjutsu" or target == "genjutsu"
                or settings.get("generic_photo_choices_version") and target in SUPPORTED_MODELS
                or settings.get("seedance25_video_editing") or settings.get("seedance25_identity_transfer")):
            raise ValueError("Несовместимый рецепт")
        if settings.get("scenario", "imgtxt") != "imgtxt" or "imgtxt" not in meta.get("supports", ()):
            raise ValueError("Модель не поддерживает видео по фото")
        if counts["video"] or counts["audio"] or not 1 <= counts["image"] <= 1 + int(meta.get("max_image_references") or 0):
            raise ValueError("Модель не поддерживает состав референсов")
        result["scenario"] = "imgtxt"
        for key, options in (("grok_mode", "grok_modes"), ("grok_resolution", "grok_resolutions"),
                             ("veo_generation_type", "veo_generation_types"), ("veo_resolution", "veo_resolutions"),
                             ("omni_resolution", "omni_resolutions")):
            if meta.get(options):
                choices = meta[options]
                default = next((value for value in choices if "IMAGE" in value.upper()), None) if key == "veo_generation_type" else None
                result[key] = _pick(settings.get(key), choices, default=default)
    if target == "seedance_2_5":
        result["seedance25_resolution"] = _pick(settings.get("seedance25_resolution"),
                                                meta.get("seedance25_resolutions") or ["480p", "720p"], default="720p")
    if not meta.get("ratios") or not meta.get("durations"):
        raise ValueError("Нет поддерживаемых настроек модели")
    result["ratio"] = _pick(settings.get("ratio"), meta["ratios"])
    result["duration"] = _pick(settings.get("duration"), [v for v in meta["durations"] if v > 0])
    if not result["duration"] or result["duration"] <= 0:
        raise ValueError("Нет поддерживаемой длительности")
    return result


def _curated_settings(prompt: dict, settings: dict, recipe: dict, meta: dict) -> tuple[dict, dict]:
    source, target = prompt["model"], meta["id"]
    if target not in _CURATED or recipe.get("model") != source or settings.get("model", source) != source:
        raise ValueError("Модель использует другой контракт референсов")
    required = ("scenario", "aspect_ratio", "resolution", "duration")
    if any(key not in recipe for key in required):
        raise ValueError("Рецепт модели заполнен не полностью")
    updated = {**deepcopy(recipe), "model": target}
    result = {**deepcopy(settings), "model": target}
    if (source in WAN3_MODELS) != (target in WAN3_MODELS):
        # The two engines share the storage and slot plan but not all wire
        # fields or media limits. Only convertible shapes are proposed; the
        # target's media validation is mandatory before the actual UPDATE.
        if (recipe.get("reference_file_urls") or recipe.get("reference_link_urls")
                or recipe.get("seed") is not None
                or recipe.get("output_format", "mp4") != "mp4"
                or recipe.get("return_last_frame", False)
                or recipe.get("_published_photo_options")
                or type(recipe.get("nsfw_checker")) is not bool):
            raise ValueError("Нельзя перенести настройки или привязки рецепта")
        scenario = recipe["scenario"]
        if target in HAPPYWAN_MODELS:
            scenario = {"first_frame": "frames", "first_last": "frames"}.get(scenario, scenario)
            if scenario not in {"text", "reference", "frames", "edit"}:
                raise ValueError("Режим не поддерживается")
            for key in ("seed", "reference_file_urls", "reference_link_urls"):
                updated.pop(key, None)
            updated.update(output_format="mp4", return_last_frame=False, nsfw_checker=True)
            from bot.services.happywan_contract import build_request

            build_request(
                model=HAPPYWAN_MODELS[target].provider_model, scenario=scenario, prompt=updated.get("prompt", ""),
                images=updated.get("reference_image_urls"), videos=updated.get("reference_video_urls"),
                audio_refs=updated.get("reference_audio_urls"), first_frame=updated.get("first_frame_url"),
                last_frame=updated.get("last_frame_url"), resolution=updated["resolution"],
                aspect_ratio=updated["aspect_ratio"], duration=updated["duration"], audio=updated.get("audio", True),
                nsfw_checker=True,
            )
        else:
            if scenario == "frames":
                scenario = "first_last" if recipe.get("last_frame_url") else "first_frame"
            if scenario not in {"text", "reference", "first_frame", "first_last", "edit"}:
                raise ValueError("Режим не поддерживается")
            if (recipe["duration"] not in [-1, *range(2, 31)]
                    or recipe["aspect_ratio"] not in meta.get("ratios", ())
                    or len(recipe.get("reference_image_urls") or []) > int(meta.get("max_image_references") or 0)
                    or len(recipe.get("reference_video_urls") or []) > int(meta.get("max_video_references") or 0)
                    or len(recipe.get("reference_audio_urls") or []) > int(meta.get("max_audio_references") or 0)):
                raise ValueError("Превышены ограничения модели")
            updated.pop("output_format", None)
            updated.pop("return_last_frame", None)
            updated.update(seed=None, reference_file_urls=[], reference_link_urls=[])
        updated["scenario"] = scenario
        result["scenario"] = scenario
    return result, updated


async def validate_curated_model_change(prompt: dict, original: dict, updated: dict, *, expected_slots_raw: str | None) -> None:
    """Verify fixed media and the archived shape of expired replaceable slots.

    This is an editor-only dry run; repeat compilation validates the actual
    viewer uploads/choices and fixed bytes again before generation.
    """
    if (original["model"] in WAN3_MODELS) == (updated["model"] in WAN3_MODELS):
        return
    import json
    from dataclasses import replace
    from pathlib import Path

    from bot import db as db_backend
    from bot.services.happywan_preview import validate_preview_recipe
    from bot.services.preset_manager import preset_manager
    from bot.services.wan3_prime_media import MediaInfo, validate_wan3_recipe
    from bot.services.wan3_prime_probe_cache import verified_metadata
    from bot.services.wan3_prime_repeat import source_slots
    from bot.services.wan3_prime_storage import UPLOAD_ROOT, _sha256_file

    original_slots = source_slots(original)
    if original_slots != source_slots(updated):
        raise ValueError("Новая модель изменяет привязки референсов")
    async with db_backend.connect() as db:
        db.row_factory = db_backend.Row
        owner = await (await db.execute(
            "SELECT owner_id, owner_telegram_id, slots_json FROM wan3_prime_trend_recipes WHERE trend_id = ?", (prompt["id"],),
        )).fetchone()
        if not owner or expected_slots_raw is None or owner["slots_json"] != expected_slots_raw:
            raise ValueError("Исходные привязки изменились. Откройте редактор заново.")

        # Only the authoritative, complete persisted slot plan can establish
        # that a file is replaced at repeat time. A duplicate URL also used
        # by a fixed slot must still be verified as fixed.
        try:
            stored_slots = json.loads(owner["slots_json"])
            if not isinstance(stored_slots, list) or any(not isinstance(slot, dict) for slot in stored_slots):
                raise ValueError("Исходные привязки повреждены")
            by_key = {slot["key"]: slot for slot in stored_slots}
            if (len(by_key) != len(stored_slots)
                    or set(by_key) != {slot["key"] for slot in original_slots}
                    or any(by_key[slot["key"]].get("binding") not in {"fixed", "upload"}
                           or any(by_key[slot["key"]].get(key) != value for key, value in slot.items())
                           for slot in original_slots)):
                raise ValueError("Исходные привязки повреждены")
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError("Исходные привязки недоступны") from exc
        replaceable = {(slot["kind"], slot["url"]) for slot in stored_slots if slot["binding"] == "upload"}
        replaceable -= {(slot["kind"], slot["url"]) for slot in stored_slots if slot["binding"] == "fixed"}

        class PinnedProbe:
            async def probe_url(self, url, *, kind):
                row = await (await db.execute(
                    "SELECT * FROM wan3_prime_media WHERE public_url = ? AND user_id = ? AND telegram_id = ?",
                    (url, owner["owner_id"], owner["owner_telegram_id"]),
                )).fetchone()
                if not row or row["kind"] != kind:
                    raise ValueError("Не найден исходный референс")
                path = Path(row["local_path"]).resolve()
                if UPLOAD_ROOT.resolve() not in path.parents:
                    raise ValueError("Исходный референс недоступен")
                if path.is_file():
                    return await verified_metadata(row, path, _sha256_file)
                if (kind, url) not in replaceable:
                    raise ValueError("Исходный референс недоступен")
                # The original bytes will never enter a repeat: they are
                # replaced by viewer uploads/catalog choices. Use the already
                # server-owned upload metadata only for target compatibility,
                # not as evidence of a readable file or generation admission.
                try:
                    info = MediaInfo(**json.loads(row["media_info"]))
                    if (info.kind != kind or not row["sha256"]
                            or type(info.size_bytes) is not int or info.size_bytes <= 0):
                        raise ValueError("Исходные метаданные повреждены")
                except (ValueError, TypeError) as exc:
                    raise ValueError("Исходные метаданные повреждены") from exc
                return replace(info, path=str(path), url=url, sha256=row["sha256"])

        try:
            if updated["model"] in HAPPYWAN_MODELS:
                await validate_preview_recipe(updated, probe=PinnedProbe(), price_config=preset_manager.get_price_config())
            else:
                await validate_wan3_recipe(updated, PinnedProbe())
        except (ValueError, OSError) as exc:
            raise ValueError("Референсы или настройки не подходят для выбранной модели. Исходный тренд сохранён.") from exc


def _summary(settings: dict, recipe: dict | None) -> str:
    if recipe is not None:
        duration = "авто" if recipe["duration"] == -1 else f"{recipe['duration']} сек"
        screening = " · проверка безопасности" if recipe.get("nsfw_checker") is True else ""
        return f"{recipe['aspect_ratio']} · {recipe['resolution']} · {duration}{screening}"
    parts = [str(settings.get("ratio") or "")]
    if settings.get("kind") == "image":
        parts.append(str(settings.get("quality") or ""))
    else:
        parts.append(f"{settings.get('duration')} сек")
        for name in ("seedance25_resolution", "veo_resolution", "grok_resolution", "omni_resolution"):
            if name in settings:
                # The actual resolution field for each specialized model.
                model = settings.get("model", "")
                if (name == "seedance25_resolution" and model == "seedance_2_5"
                    or name == "veo_resolution" and model.startswith("veo")
                    or name == "grok_resolution" and model.startswith("grok")
                    or name == "omni_resolution" and model.startswith("gemini_omni")):
                    parts.append(str(settings[name]))
    return " · ".join(part for part in parts if part)


def model_choices(prompt: dict, recipe: dict | None) -> tuple[str, dict[str, tuple[dict, dict | None, dict]]]:
    from bot.pinterest_trend_flow_contract import _is_pinterest_prompt
    from bot.trend_api import _fallback_trend_settings

    source = str(prompt.get("model") or "")
    if _is_pinterest_prompt(prompt):
        # The system Pinterest card is restored with its separate selectable
        # model contract; editing the stored model would have no durable effect.
        return source, {}
    saved = prompt.get("generation_settings") or {}
    settings = saved if saved else _fallback_trend_settings(prompt)
    kind = settings.get("kind")
    if source in _CURATED:
        kind = "video"
    options = {}
    spec = WAN3_MODELS.get(source) or HAPPYWAN_MODELS.get(source)
    label = spec.label if spec else source
    for meta in _catalog(kind):
        target = meta["id"]
        if target == source:
            label = str(meta.get("label") or source)
            continue
        try:
            if source in _CURATED:
                if recipe is None:
                    continue
                updated, updated_recipe = _curated_settings(prompt, settings, recipe, meta)
            else:
                updated, updated_recipe = _ordinary_settings(prompt, settings, meta), None
            options[target] = (updated, updated_recipe, {"id": target, "label": str(meta.get("label") or target),
                                                        "summary": _summary(updated, updated_recipe)})
        except (ValueError, TypeError, KeyError):
            continue
    return label, options
