"""Public, anonymous projection of existing repeat-reference permissions."""

import logging

from bot.canonical_repeat_recipe import (
    CanonicalRepeatError,
    canonical_image_slot_modes,
    canonical_image_slots,
    downstream_fixed_reference_consent,
    repeat_ancestor_id,
    resolve_canonical_repeat_recipe,
    resolve_video_chain_source,
)

logger = logging.getLogger(__name__)


async def reference_status(entry, load):
    from bot.database import generation_repeat_reference_selection
    from bot.video_repeat_reference_contract import (
        VideoRepeatContractError,
        active_video_recipe,
        effective_video_repeat_grant,
    )

    try:
        chain = repeat_ancestor_id(entry) is not None
        root = await resolve_canonical_repeat_recipe(entry, load)
        if entry["type"] == "image":
            fixed = generation_repeat_reference_selection(root)
            inherited = bool((entry.get("request_data") or {}).get("private_repeat_reference_images"))
            if chain and (fixed or inherited) and not downstream_fixed_reference_consent(
                root.get("feed_repeat_reference_selection")
            ):
                return "not_granted"
            if chain:
                slots, _ = canonical_image_slot_modes(root, retained_grant=fixed, prior_inherited=inherited)
            else:
                slots = canonical_image_slots(root)
        else:
            recipe = active_video_recipe(root)
            slots = [*recipe["images"], *recipe["videos"], *recipe["audio"]]
            grant = effective_video_repeat_grant(root) or {}
            fixed = [*grant.get("images", []), *grant.get("videos", [])]
            if chain and fixed and not downstream_fixed_reference_consent(root.get("feed_repeat_reference_selection")):
                return "not_granted"
            await resolve_video_chain_source(entry, load)
        return "granted" if fixed else "replaceable" if slots else "no_references"
    except (CanonicalRepeatError, VideoRepeatContractError, KeyError, TypeError, ValueError):
        return "unavailable"


async def attach_reference_status(cards):
    from bot import database
    from bot import db as db_backend

    candidates = [card for card in cards if type(card.get("id")) is int
                  and card.get("gen_type") in {"image", "video"} and not card.get("genjutsu_recipe_id")]
    ids = list(dict.fromkeys(card["id"] for card in candidates))
    if not ids:
        return
    placeholders = ",".join("?" for _ in ids)
    try:
        async with db_backend.connect(database.DATABASE_PATH) as conn:
            conn.row_factory = db_backend.Row
            rows = await (await conn.execute(f"""
                WITH RECURSIVE ancestry(id, depth) AS (
                    SELECT id, 0 FROM generation_tasks WHERE id IN ({placeholders})
                    UNION
                    SELECT COALESCE(t.source_feed_gen_id,
                        CASE WHEN t.action_type IN ('repeat', 'remix') THEN t.parent_generation_id END),
                        a.depth + 1
                    FROM ancestry a JOIN generation_tasks t ON t.id = a.id
                    WHERE a.depth < 31 AND COALESCE(t.source_feed_gen_id,
                        CASE WHEN t.action_type IN ('repeat', 'remix') THEN t.parent_generation_id END) IS NOT NULL
                )
                SELECT t.id, t.user_id, t.type, t.status, t.model, t.is_public_feed, t.is_profile_visible,
                       t.source_feed_gen_id, t.parent_generation_id, t.action_type, t.request_data, t.result_url,
                       t.feed_repeat_reference_selection, t.feed_reference_selection, t.feed_references_visible
                FROM generation_tasks t JOIN (SELECT DISTINCT id FROM ancestry) a ON t.id = a.id
            """, ids)).fetchall()
        lookup = {row["id"]: {**dict(row), "request_data": database._parse_json_dict(row["request_data"])}
                  for row in rows}

        async def load(item_id):
            return lookup.get(item_id)

        for card in candidates:
            entry = lookup.get(card["id"])
            card["reference_permission"] = await reference_status(entry, load) if entry else "unavailable"
    except Exception as exc:  # noqa: BLE001 - optional decoration must not break feed retrieval
        # Keep the feed available if the optional UI projection cannot be read.
        logger.warning("Repeat reference indicator unavailable: %s", type(exc).__name__)
        for card in candidates:
            card["reference_permission"] = "unavailable"
