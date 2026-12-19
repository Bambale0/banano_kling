"""Owner-only hints reconstructed from an unchanged, still accessible repeat plan."""
import asyncio
import json
import logging

from bot import database
from bot import db as db_backend
from bot.config import config
from bot.services.happywan_repeat_choices import choice_identity
from bot.services.wan3_prime_media import Wan3PrimeValidationError

logger = logging.getLogger(__name__)


def photo_targets(plan: dict, saved: dict, eligible: list[int]) -> list[dict]:
    if not plan.get("hash") or plan["hash"] != saved.get("repeat_plan_hash"):
        return []
    fields = {field["key"]: field for field in plan.get("personalization_fields", [])}
    values = saved.get("repeat_user_values") or {}
    targets = []
    images = (slot for slot in plan["slots"] if slot["kind"] == "image")
    for index, slot in enumerate(images):
        if index not in eligible or slot["binding"] != "choice":
            continue
        field = fields.get(slot["choice_key"])
        if not field or not field.get("image_choices"):
            continue
        target = {"index": index, "label": field["label"]}
        for choice in field["image_choices"]:
            if choice["id"] == values.get(field["key"]) and choice_identity(choice["image_url"]):
                target["preview"] = choice["image_url"]
                break
        targets.append(target)
    return targets


async def _load_targets(telegram_id: int, task: dict) -> list[dict]:
    from bot.services.wan3_prime_lifecycle import Wan3PrimeActor
    from bot.services.wan3_prime_repeat import get_repeat_plan
    from bot.services.wan3_prime_trends import get_trend_plan

    async with db_backend.connect(database.DATABASE_PATH) as db:
        db.row_factory = db_backend.Row
        row = await (await db.execute(
            "SELECT user_id, raw_recipe FROM wan3_prime_intents WHERE internal_task_id = ? AND telegram_id = ?",
            (task["task_id"], telegram_id),
        )).fetchone()
    if not row:
        return []
    saved = json.loads(row["raw_recipe"])
    if not saved.get("repeat_user_values") or not saved.get("repeat_plan_hash"):
        return []
    actor = Wan3PrimeActor(user_id=int(row["user_id"]), telegram_id=telegram_id, is_admin=config.is_admin(telegram_id))
    if saved.get("trend_id"):
        plan = await get_trend_plan(actor, saved["trend_id"])
    else:
        plan = await get_repeat_plan(actor, saved.get("source_feed_gen_id"))
    if plan["recipe"]["model"] != task["model"]:
        return []
    return photo_targets(plan, saved, task["repeat_image_slot_indices"])


async def owner_photo_targets(telegram_id: int, task: dict) -> list[dict]:
    data = task.get("request_data") or {}
    if not task.get("repeat_image_slot_indices") or not (data.get("trend_id") or data.get("source_feed_gen_id")):
        return []
    try:
        # Optional hints must not prevent opening a task after a withdrawal.
        return await asyncio.wait_for(_load_targets(telegram_id, task), timeout=2)
    except Wan3PrimeValidationError:
        return []
    except Exception as exc:  # noqa: BLE001 - omit all hints on storage or legacy recipe errors
        logger.warning("Photo hints unavailable task_id=%s error=%s", task["task_id"], type(exc).__name__)
        return []
