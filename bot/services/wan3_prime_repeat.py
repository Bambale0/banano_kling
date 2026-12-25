"""Complete Wan recipes with per-slot, server-checked publication consent.

Public plans contain settings and slot roles, never the author's hidden prompt or
reference URLs. Only the compiler may combine consented originals with uploads.
"""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from types import SimpleNamespace
from typing import Any

from bot.canonical_repeat_recipe import (
    CanonicalRepeatError,
    resolve_canonical_repeat_recipe,
    resolve_video_chain_source,
)
from bot.services.wan3_models import wan3_model_spec
from bot.services.wan3_prime_media import (
    Wan3PrimeValidationError,
    normalize_wan3_body,
)

OUTPUT_FIELDS = ("resolution", "aspect_ratio", "duration", "audio", "nsfw_checker", "seed")
ARRAY_FIELDS = {
    "reference_image_urls": "image", "reference_video_urls": "video",
    "reference_audio_urls": "audio", "reference_file_urls": "file", "reference_link_urls": "link",
}
FRAME_FIELDS = ("first_frame_url", "last_frame_url")
RECIPE_FIELDS = ("model", "scenario", "prompt", *OUTPUT_FIELDS, *FRAME_FIELDS, *ARRAY_FIELDS)
PUBLIC_REQUEST_FIELDS = (*RECIPE_FIELDS, "source_feed_gen_id", "trend_id", "repeat_plan_hash", "repeat_replacements", "repeat_user_values")


def client_recipe(body: dict[str, Any]) -> dict[str, Any]:
    data = normalize_wan3_body(body)
    # Authentication and server-internal fields must never enter snapshots.
    from bot.services.happywan_preview import is_happywan_model

    fields = PUBLIC_REQUEST_FIELDS
    if is_happywan_model(data.get("model")):
        fields = (*fields, "output_format", "return_last_frame")
    return {key: deepcopy(data[key]) for key in fields if key in data}


def _json_object(value) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def source_recipe(source: dict[str, Any]) -> dict[str, Any]:
    try:
        model = wan3_model_spec(source.get("model") or "invalid").key
    except ValueError as exc:
        raise Wan3PrimeValidationError("Откройте повтор с моделью исходной публикации", status=409) from exc
    from bot.services.happywan_preview import is_happywan_model

    data = normalize_wan3_body(_json_object(source.get("request_data")))
    if not data.get("scenario"):
        raise Wan3PrimeValidationError("Рецепт Wan сохранён не полностью", status=409)
    fields = (*RECIPE_FIELDS, "output_format", "return_last_frame") if is_happywan_model(model) else RECIPE_FIELDS
    result = {key: deepcopy(data[key]) for key in fields if key in data}
    result["model"] = model
    result.setdefault("prompt", str(source.get("prompt") or ""))
    if is_happywan_model(model):
        result.setdefault("output_format", "mp4")
        result.setdefault("return_last_frame", False)
        result.pop("seed", None)
    for name in ARRAY_FIELDS:
        values = result.setdefault(name, [])
        if not isinstance(values, list) or any(not isinstance(value, str) or not value for value in values):
            raise Wan3PrimeValidationError("Исходные референсы повреждены", status=409)
    return result


def source_slots(recipe: dict[str, Any]) -> list[dict[str, Any]]:
    slots = []
    for field in FRAME_FIELDS:
        if recipe.get(field):
            slots.append({"key": field, "kind": "image", "role": field.removesuffix("_url"), "field": field,
                          "index": 0, "url": recipe[field]})
    for field, kind in ARRAY_FIELDS.items():
        for index, value in enumerate(recipe.get(field) or []):
            role = "source_video" if recipe["scenario"] == "edit" and kind == "video" and index == 0 else "reference"
            slots.append({"key": f"{kind}:{index}", "kind": kind, "role": role, "field": field, "index": index, "url": value})
    return slots


def build_repeat_plan(source: dict[str, Any]) -> dict[str, Any]:
    from bot.services.media_input_utils import resolve_reference_source
    from bot.video_repeat_reference_contract import parse_video_repeat_grant

    # Publishing a completed result explicitly enables repeating THAT result.
    # Its ancestry is provenance, not an authorization veto. The author's
    # submitted slot bindings still decide which hidden inputs stay server-side
    # and which inputs the next visitor must upload.
    recipe = source_recipe(source)
    try:
        grant = parse_video_repeat_grant(source.get("feed_repeat_reference_selection"))
    except ValueError as exc:
        raise Wan3PrimeValidationError("Повтор недоступен. Откройте публикацию заново.", status=409) from exc
    grant = grant or {"version": 1, "images": [], "videos": []}
    slots = source_slots(recipe)
    fixed = set()
    for kind, plural in (("image", "images"), ("video", "videos")):
        candidates = [slot["url"] for slot in slots if slot["kind"] == kind]
        for value in grant[plural]:
            try:
                resolved = resolve_reference_source(value, candidates)
            except ValueError as exc:
                raise Wan3PrimeValidationError("Не удалось подготовить повтор. Откройте публикацию заново.", status=409) from exc
            if resolved is None:
                raise Wan3PrimeValidationError("Разрешённый референс отсутствует в рецепте", status=409)
            fixed.add(resolved)
    for slot in slots:
        slot["binding"] = "fixed" if slot["kind"] in {"image", "video"} and slot["url"] in fixed else "upload"
    revision = {
        "id": source.get("id"), "user_id": source.get("user_id"), "recipe": recipe, "grant": grant,
        "status": source.get("status"), "is_public_feed": bool(source.get("is_public_feed")),
        "is_profile_visible": bool(source.get("is_profile_visible")),
    }
    digest = hashlib.sha256(json.dumps(revision, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return {"source_id": int(source.get("id") or 0), "owner_id": int(source.get("user_id") or 0),
            "owner_telegram_id": int(source.get("telegram_id") or 0), "recipe": recipe, "slots": slots, "hash": digest}


def public_plan(plan: dict[str, Any]) -> dict[str, Any]:
    from bot.repeat_personalization import public_repeat_fields

    recipe = plan["recipe"]
    fields = plan.get("personalization_fields") or []
    from bot.services.happywan_preview import is_happywan_model

    output_fields = (*OUTPUT_FIELDS, "output_format", "return_last_frame") if is_happywan_model(recipe["model"]) else OUTPUT_FIELDS
    return {"ok": True, **({"repeat_user_fields": public_repeat_fields(fields)} if fields else {}), **({"trend_id": plan["trend_id"]} if plan.get("trend_id") else {"source_feed_gen_id": plan["source_id"]}), "repeat_plan_hash": plan["hash"],
            "recipe": {"model": recipe["model"], "scenario": recipe["scenario"], "prompt": "",
                       **{key: recipe[key] for key in output_fields if key in recipe}},
            "slots": [{**{key: slot[key] for key in ("key", "kind", "role", "index", "binding")},
                       **({"choice_key": slot["choice_key"]} if slot["binding"] == "choice" else {}),
                       **({"label": slot["label"]} if slot.get("label") and slot["binding"] in {"upload", "choice"} else {})}
                      for slot in plan["slots"]]}


def ensure_repeat_model_available(actor, model):
    from bot.services.happywan_preview import can_use_happywan, is_happywan_model
    from bot.services.preset_manager import preset_manager

    if is_happywan_model(model) and not can_use_happywan(model, actor.is_admin, preset_manager.get_price_config()):
        raise Wan3PrimeValidationError("Модель временно недоступна", status=403)


async def _verified_origin_trend(db, root: dict[str, Any]) -> int | None:
    """Only a persisted curated run, not a client-supplied trend id, grants slots."""
    from bot.services.happywan_preview import is_happywan_model

    data = _json_object(root.get("request_data"))
    trend_id = data.get("trend_id")
    if (root.get("action_type") != "trend" or not root.get("task_id")
            or not is_happywan_model(root.get("model"))
            or type(trend_id) is not int or trend_id <= 0):
        return None
    row = await (await db.execute(
        "SELECT run.trend_id, recipe.slots_json FROM trend_generation_runs run "
        "JOIN wan3_prime_trend_recipes recipe ON recipe.trend_id = run.trend_id "
        "WHERE run.task_id = ? AND run.user_id = ?",
        (root["task_id"], root["user_id"]),
    )).fetchone()
    if not row or row["trend_id"] != trend_id:
        return None
    slots = json.loads(row["slots_json"])
    # Ordinary all-replaceable results keep their existing publication contract.
    return trend_id if any(slot["binding"] == "fixed" for slot in slots) else None


def _bind_curated_publication(source_id, root, trend):
    """Keep the approved recipe, but never turn a viewer upload into a fixed asset."""
    from bot.services.media_input_utils import reference_source_identity

    actual = source_recipe(root)
    actual_slots = {slot["key"]: slot for slot in source_slots(actual)}
    if (actual["model"] != trend["recipe"]["model"] or actual["scenario"] != trend["recipe"]["scenario"]
            or set(actual_slots) != {slot["key"] for slot in trend["slots"]}):
        raise Wan3PrimeValidationError("Параметры тренда изменились. Откройте повтор заново", status=409)
    for slot in trend["slots"]:
        previous = actual_slots[slot["key"]]
        if (previous["kind"], previous["field"], previous["index"]) != (slot["kind"], slot["field"], slot["index"]):
            raise Wan3PrimeValidationError("Параметры тренда изменились. Откройте повтор заново", status=409)
        if slot["binding"] == "fixed" and reference_source_identity(previous["url"]) != reference_source_identity(slot["url"]):
            raise Wan3PrimeValidationError("Закреплённые референсы тренда изменились. Откройте повтор заново", status=409)
    base_hash = trend.get("source_hash", trend["hash"])
    root_hash = build_repeat_plan(root)["hash"]
    recipe = deepcopy(trend["recipe"])
    if not trend.get("personalization_fields"):
        recipe["prompt"] = actual["prompt"]
    for key in (*OUTPUT_FIELDS, "output_format", "return_last_frame"):
        if key in actual:
            recipe[key] = actual[key]
    result = {**trend, "recipe": recipe, "source_id": source_id, "canonical_recipe_id": root["id"],
              "origin_trend_id": trend["trend_id"], "source_hash": base_hash, "publication_hash": root_hash,
              "media_owner_id": trend["owner_id"], "media_owner_telegram_id": trend["owner_telegram_id"],
              "owner_id": root["user_id"], "owner_telegram_id": root["telegram_id"]}
    result.pop("trend_id")
    result["hash"] = hashlib.sha256(f"{source_id}:{root_hash}:{trend['hash']}".encode()).hexdigest()
    return result


async def get_repeat_plan(actor, source_id: int) -> dict[str, Any]:
    from bot import database

    if isinstance(source_id, bool) or not isinstance(source_id, int) or source_id <= 0:
        raise Wan3PrimeValidationError("Некорректная публикация", status=400)
    card = await database.get_profile_generation_card(source_id, viewer_user_id=actor.user_id, include_unavailable=True)
    source = await database.get_generation_task_payload(source_id) if card else None
    if not source or source.get("status") != "completed" or source.get("type") != "video":
        raise Wan3PrimeValidationError("Публикация больше недоступна", status=404)
    if not (source.get("is_public_feed") or source.get("is_profile_visible")):
        raise Wan3PrimeValidationError("Публикация больше недоступна", status=404)
    from bot.services.happywan_preview import is_happywan_model

    try:
        root = (await resolve_canonical_repeat_recipe(source, database.get_generation_task_payload)
                if is_happywan_model(source.get("model")) else {})
        if (root.get("action_type") == "trend" and root.get("task_id")
                and _json_object(root.get("request_data")).get("trend_id")):
            from bot import db as db_backend
            from bot.services.wan3_prime_trends import get_trend_plan

            async with db_backend.connect(database.DATABASE_PATH) as db:
                db.row_factory = db_backend.Row
                origin = await _verified_origin_trend(db, dict(root))
            if origin is not None:
                trend = await get_trend_plan(actor, origin)
                return _bind_curated_publication(source_id, dict(root), trend)
        recipe_source = await resolve_video_chain_source(source, database.get_generation_task_payload)
    except CanonicalRepeatError as exc:
        raise Wan3PrimeValidationError(str(exc), status=409, code="repeat_plan_changed") from exc
    recipe_id = int(recipe_source.get("id") or source_id)
    plan = build_repeat_plan(recipe_source)
    if recipe_id != source_id:
        plan["canonical_recipe_id"] = recipe_id
        plan["source_id"] = source_id
    ensure_repeat_model_available(actor, plan["recipe"]["model"])
    from bot.repeat_personalization import get_repeat_fields, personalization_allowed
    from bot.services.happywan_preview import is_happywan_model

    if personalization_allowed(getattr(actor, "telegram_id", 0)):
        fields = await get_repeat_fields(recipe_id)
        if is_happywan_model(plan["recipe"]["model"]):
            from bot.services.happywan_repeat_choices import (
                choice_identity,
                published_path,
            )

            # Only explicit uploaded photos are enabled for HappyWan; historical text-only
            # drafts remain unaffected. No pending or withdrawn catalog authorizations.
            photo_fields = [field for field in fields if field.get("image_choices")]
            for field in photo_fields:
                for option in field["image_choices"]:
                    identity = choice_identity(option["image_url"])
                    if not identity or identity[0] != recipe_id or not await published_path(*identity):
                        raise Wan3PrimeValidationError("Варианты публикации изменились. Откройте её заново", status=409, code="repeat_plan_changed")
            if photo_fields:
                publication_hash = hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
                plan["source_hash"] = plan["hash"]
                plan["personalization_hash"] = publication_hash
                plan["hash"] = hashlib.sha256(f"{plan['hash']}:{publication_hash}".encode()).hexdigest()
            # A viewer can supply their own upload for a replaceable photo slot.
            # This does not grant access to any author media. Preserve the hash
            # of the actual stored fields for the final publication recheck.
            fields = [{**field, "allow_custom_image": True} for field in photo_fields]
        if fields:
            from bot.repeat_personalization import assign_catalog_image_slots

            plan["personalization_fields"] = fields
            plan["slots"] = assign_catalog_image_slots(plan["slots"], fields)
    return plan


class ConsentedMediaProbe:
    """A capability for exact consented URLs, never blanket cross-user access."""
    def __init__(self, probe, actor, plan, selected_images=()):
        self.viewer = probe.for_actor(actor) if hasattr(probe, "for_actor") else probe
        owner = SimpleNamespace(user_id=plan.get("media_owner_id", plan["owner_id"]),
                                telegram_id=plan.get("media_owner_telegram_id", plan["owner_telegram_id"]))
        self.owner = probe.for_actor(owner) if hasattr(probe, "for_actor") else probe
        self.allowed = {(slot["kind"], slot["url"]) for slot in plan["slots"] if slot["binding"] == "fixed"}
        self.selected_images = frozenset(selected_images)

    async def probe_url(self, url: str, *, kind: str):
        from bot.services.media_input_utils import reference_source_identity

        source_kind, source_path = reference_source_identity(url)
        consented_local_image = (kind, url) in self.allowed and source_kind == "local" and (
            source_path.startswith(("static/uploads/repeat-choices/", "static/uploads/refs/image/"))
        )
        if kind == "image" and (url in self.selected_images or consented_local_image):
            import asyncio
            from dataclasses import replace

            from bot.services.happywan_repeat_choices import (
                choice_identity,
                published_path,
            )
            from bot.services.media_input_utils import resolve_local_upload_path

            identity = choice_identity(url)
            path = str(await published_path(*identity) or "") if identity else resolve_local_upload_path(url)
            if not path:
                raise Wan3PrimeValidationError("Изображение варианта больше недоступно")
            info = await self.viewer.probe_file(path, kind="image")

            def digest():
                with open(path, "rb") as stream:
                    return hashlib.file_digest(stream, "sha256").hexdigest()

            return replace(info, url=url, sha256=await asyncio.to_thread(digest), local_repeat_image=True)
        probe = self.owner if (kind, url) in self.allowed else self.viewer
        return await probe.probe_url(url, kind=kind)

    async def probe_file(self, path: str, *, kind: str):
        return await self.viewer.probe_file(path, kind=kind)


async def compile_repeat(actor, body: dict[str, Any], probe):
    public_input = client_recipe(body)
    source_id = public_input.get("source_feed_gen_id")
    trend_id = public_input.get("trend_id")
    if source_id and trend_id:
        raise Wan3PrimeValidationError("Choose a publication or a curated trend, not both")
    if trend_id:
        from bot.services.wan3_prime_trends import get_trend_plan
        plan = await get_trend_plan(actor, trend_id)
    else:
        plan = await get_repeat_plan(actor, source_id)
    if public_input.get("repeat_plan_hash") != plan["hash"]:
        raise Wan3PrimeValidationError(
            "Повтор недоступен. Откройте публикацию заново.", status=409,
            code="repeat_plan_changed" if (
                plan.get("personalization_hash")
                or (plan["recipe"]["model"] in {"happywan", "happywan_prime"} and "repeat_user_values" in public_input)
            ) else "validation_error",
        )
    if wan3_model_spec(public_input.get("model")).key != plan["recipe"]["model"]:
        raise Wan3PrimeValidationError("Модель должна соответствовать исходной публикации", status=409)
    replacements = public_input.get("repeat_replacements", {})
    expected = {slot["key"] for slot in plan["slots"] if slot["binding"] == "upload"}
    if not isinstance(replacements, dict) or set(replacements) != expected:
        raise Wan3PrimeValidationError("Загрузите свои файлы для каждого заменяемого места", status=409)
    if any(not isinstance(value, str) or not value.strip() for value in replacements.values()):
        raise Wan3PrimeValidationError("Пустой заменяемый референс", status=400)
    if any(public_input.get(key) for key in (*FRAME_FIELDS, *ARRAY_FIELDS)):
        raise Wan3PrimeValidationError("При повторе используйте пронумерованные места для референсов", status=409)
    if public_input.get("scenario", plan["recipe"]["scenario"]) != plan["recipe"]["scenario"]:
        raise Wan3PrimeValidationError("Режим должен соответствовать исходной публикации", status=409)
    compiled = deepcopy(plan["recipe"])
    fields = plan.get("personalization_fields") or []
    selected_images: list[str] = []
    selected_by_key: dict[str, str] = {}
    if any(slot["binding"] == "choice" for slot in plan["slots"]):
        from bot.repeat_personalization import repeat_image_references

        if "repeat_user_values" not in public_input:
            raise Wan3PrimeValidationError("Выберите варианты изображений для повтора", status=409)
        try:
            selected_images = repeat_image_references(
                fields, public_input["repeat_user_values"], telegram_id=actor.telegram_id,
            )
        except ValueError as exc:
            raise Wan3PrimeValidationError(str(exc)) from exc
        selected_by_key = {
            str(field["key"]): url for field, url in zip(
                (field for field in fields if field.get("image_choices")), selected_images,
            )
        }
    for slot in plan["slots"]:
        if slot["binding"] not in {"upload", "choice"}:
            continue
        value = (selected_by_key[slot["choice_key"]] if slot["binding"] == "choice"
                 else replacements[slot["key"]].strip())
        # Even a known original URL cannot be smuggled in as a user's upload.
        if (slot["binding"] == "upload" and actor.user_id != plan["owner_id"]
                and any(value == item["url"] for item in plan["slots"])):
            raise Wan3PrimeValidationError("Загрузите собственный файл для заменяемого места", status=403)
        if slot["field"] in FRAME_FIELDS:
            compiled[slot["field"]] = value
        else:
            compiled[slot["field"]][slot["index"]] = value
    for key in OUTPUT_FIELDS:
        if key in public_input:
            compiled[key] = public_input[key]
    edits = public_input.get("prompt", "")
    if not isinstance(edits, str):
        raise Wan3PrimeValidationError("Изменения должны быть текстом")
    original = str(compiled.get("prompt") or "")
    if (plan.get("trend_id") or plan.get("origin_trend_id")) and fields and "repeat_user_values" not in public_input:
        raise Wan3PrimeValidationError("Заполните параметры повтора тренда", status=409)
    if "repeat_user_values" in public_input:
        from bot.repeat_personalization import (
            append_repeat_images,
            render_repeat_base,
            repeat_image_references,
        )
        if not fields:
            raise Wan3PrimeValidationError("Для этой публикации параметры повтора не настроены")
        try:
            images = repeat_image_references(fields, public_input["repeat_user_values"], telegram_id=actor.telegram_id)
            selected_images = images
            if images and compiled["scenario"] not in {"reference", "edit"}:
                raise ValueError("Выбор изображений доступен в режиме референсов или редактирования")
            existing = list(compiled.get("reference_image_urls") or [])
            if selected_by_key:
                positions = {
                    str(slot["choice_key"]): slot["index"] for slot in plan["slots"]
                    if slot["binding"] == "choice" and slot["field"] == "reference_image_urls"
                }
                indices = []
                for field in fields:
                    if not field.get("image_choices"):
                        continue
                    key = str(field["key"])
                    position = positions.get(key)
                    if position is None or position >= len(existing) or existing[position] != selected_by_key[key]:
                        raise ValueError("Выбранное фото не попало в нужное место повтора")
                    indices.append(position + 1)
            else:
                indices = append_repeat_images(existing, images)
            original = render_repeat_base(original, fields, public_input["repeat_user_values"], image_indices=indices)
            compiled["reference_image_urls"] = existing
        except ValueError as exc:
            raise Wan3PrimeValidationError(str(exc)) from exc
    compiled["prompt"] = original if not edits.strip() else (original + "\n\nUser requested changes:\n" + edits.strip()).strip()
    context = {"source_id": plan["source_id"], "owner_id": plan["owner_id"], "source_hash": plan.get("source_hash", plan["hash"])}
    if plan.get("canonical_recipe_id") is not None:
        context["canonical_recipe_id"] = plan["canonical_recipe_id"]
    context["canonical_fixed_video_slots"] = any(slot["binding"] == "fixed" for slot in plan["slots"])
    if "repeat_user_values" in public_input:
        context["personalization_hash"] = plan.get("personalization_hash") or hashlib.sha256(
            json.dumps(fields, sort_keys=True, ensure_ascii=False).encode(),
        ).hexdigest()
    if plan.get("personalization_hash"):
        context["happywan_choices"] = True
    if plan.get("trend_id"):
        context["trend_id"] = plan["trend_id"]
    if plan.get("origin_trend_id"):
        context["origin_trend_id"] = plan["origin_trend_id"]
        context["publication_hash"] = plan["publication_hash"]
    return compiled, ConsentedMediaProbe(probe, actor, plan, selected_images), context, public_input


async def verify_repeat_in_transaction(db, context: dict[str, Any]) -> None:
    from bot import db as db_backend

    if not context:
        return
    if context.get("trend_id"):
        from bot.services.wan3_prime_trends import verify_trend_in_transaction
        await verify_trend_in_transaction(db, context)
        return
    async def load_task(task_id):
        row = await (await db.execute(
            "SELECT * FROM generation_tasks WHERE id = ?" + (" FOR SHARE" if db_backend.is_postgres() else ""),
            (task_id,),
        )).fetchone()
        return dict(row) if row else None

    row = await load_task(context["source_id"])
    if context.get("origin_trend_id"):
        from bot.services.wan3_prime_trends import verify_trend_in_transaction

        try:
            root = await resolve_canonical_repeat_recipe(row or {}, load_task)
            if (root["id"] != context.get("canonical_recipe_id")
                    or build_repeat_plan(dict(root))["hash"] != context["publication_hash"]
                    or await _verified_origin_trend(db, dict(root)) != context["origin_trend_id"]):
                raise CanonicalRepeatError("Исходный тренд изменился")
        except CanonicalRepeatError as exc:
            raise Wan3PrimeValidationError("Повтор недоступен. Откройте публикацию заново.", status=409,
                                           code="repeat_plan_changed") from exc
        await verify_trend_in_transaction(db, {**context, "trend_id": context["origin_trend_id"]})
        return
    if row and context.get("canonical_recipe_id") is not None:
        try:
            row = await resolve_video_chain_source(row, load_task)
        except CanonicalRepeatError:
            row = None
        if row and row.get("id") != context["canonical_recipe_id"]:
            row = None
    if (not row or row["status"] != "completed" or not (row["is_public_feed"] or row["is_profile_visible"])
            or build_repeat_plan(row)["hash"] != context["source_hash"]):
        raise Wan3PrimeValidationError(
            "Повтор недоступен. Откройте публикацию заново.", status=409,
            code="repeat_plan_changed" if context.get("happywan_choices") else "validation_error",
        )
    if context.get("personalization_hash"):
        from bot.repeat_personalization import _decode_fields
        fields_row = await (await db.execute(
            "SELECT fields_json FROM generation_repeat_personalization WHERE generation_id = ?"
            + (" FOR SHARE" if db_backend.is_postgres() else ""),
            (context.get("canonical_recipe_id") or context["source_id"],),
        )).fetchone()
        fields = _decode_fields(fields_row["fields_json"]) if fields_row else []
        digest = hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        if digest != context["personalization_hash"]:
            raise Wan3PrimeValidationError(
                "Параметры повтора изменились. Откройте повтор заново", status=409,
                code="repeat_plan_changed" if context.get("happywan_choices") else "validation_error",
            )


def legacy_video_plan(source: dict[str, Any]) -> dict[str, Any]:
    """Bridge publication checkboxes to Wan's complete, ordered slot contract."""
    plan = build_repeat_plan(source)
    groups = {"images": [], "videos": []}
    for slot in plan["slots"]:
        if slot["kind"] not in {"image", "video"}:
            continue
        kind = "images" if slot["kind"] == "image" else "videos"
        groups[kind].append({"url": slot["url"], "index": len(groups[kind]), "kind": kind,
                             "role": slot["role"] if slot["role"] in {"first_frame", "last_frame"} else "reference",
                             "binding": slot["binding"]})
    return {"version": 1, "model": plan["recipe"]["model"], "scenario": plan["recipe"]["scenario"],
            "public_scenario": plan["recipe"]["scenario"], **groups,
            "audio": list(plan["recipe"].get("reference_audio_urls") or [])}
