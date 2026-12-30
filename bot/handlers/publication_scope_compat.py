from __future__ import annotations

import asyncio
import importlib.abc
import importlib.machinery
import json
import logging
import sys
import uuid
from datetime import UTC, datetime
from typing import Any
from weakref import WeakKeyDictionary

from aiogram import F, Router, types
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot import database, keyboards
from bot import db as db_backend
from bot.miniapp_links import bot_start_link, telegram_repeat_share_url

logger = logging.getLogger(__name__)
router = Router(name="publication_scope_compat")

_SCHEMA_READY_PATHS: set[str] = set()
_SCHEMA_READY_LOCKS: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = WeakKeyDictionary()
_INSTALLED = False
_MINIAPP_HOOK_INSTALLED = False
_COMMON_PATCHED = False

_ORIGINAL_SHARE_TO_FEED = database.share_to_feed
_ORIGINAL_GENERATION_ROW_TO_CARD = database._generation_row_to_card
_ORIGINAL_IMAGE_RESULT_KEYBOARD = keyboards.get_image_result_keyboard
_ORIGINAL_VIDEO_RESULT_KEYBOARD = keyboards.get_video_result_keyboard


def _row_value(row: Any, key: str, default: Any = None) -> Any:
    if row is None:
        return default
    try:
        if hasattr(row, "keys") and key not in row.keys():  # noqa: SIM118 - Row membership checks values
            return default
        return row[key]
    except (AttributeError, IndexError, KeyError, TypeError):
        return getattr(row, key, default)


def _publication_scope_from_row(row: Any) -> str:
    if bool(_row_value(row, "is_public_feed", False)):
        return "feed"
    if bool(_row_value(row, "is_profile_visible", False)):
        return "profile"
    return "private"


def _with_publication_scope(card: dict[str, Any] | None, row: Any) -> dict[str, Any] | None:
    if not card:
        return card
    scope = _publication_scope_from_row(row)
    card["is_public_feed"] = scope == "feed"
    card["is_profile_visible"] = scope in {"feed", "profile"}
    card["publication_scope"] = scope
    card["feed_interactions_enabled"] = scope == "feed"
    return card


def _generation_row_to_card_scoped(*args, **kwargs):
    row = args[0] if args else kwargs.get("row")
    return _with_publication_scope(_ORIGINAL_GENERATION_ROW_TO_CARD(*args, **kwargs), row)


def _schema_ready_lock() -> asyncio.Lock:
    """Only one request per loop may initialize publication schema."""
    loop = asyncio.get_running_loop()
    lock = _SCHEMA_READY_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _SCHEMA_READY_LOCKS[loop] = lock
    return lock


async def _ensure_publication_scope_schema() -> None:
    database_path = str(database.DATABASE_PATH)
    if database_path in _SCHEMA_READY_PATHS:
        return

    async with _schema_ready_lock():
        if database_path in _SCHEMA_READY_PATHS:
            return
        await _prepare_publication_scope_schema(database_path)


async def _prepare_publication_scope_schema(database_path: str) -> None:
    async with db_backend.connect(database.DATABASE_PATH, timeout=15) as db:
        migrations = (
            ("is_profile_visible", "ALTER TABLE generation_tasks ADD COLUMN is_profile_visible BOOLEAN DEFAULT FALSE"),
            ("profile_published_at", "ALTER TABLE generation_tasks ADD COLUMN profile_published_at TIMESTAMP"),
            ("feed_reference_selection", "ALTER TABLE generation_tasks ADD COLUMN feed_reference_selection TEXT"),
            ("feed_repeat_reference_selection", "ALTER TABLE generation_tasks ADD COLUMN feed_repeat_reference_selection TEXT"),
        )
        existing: set[str] = set()
        postgres = db_backend.is_postgres()
        if postgres:
            # Avoid AccessExclusiveLock convoys: concurrent authenticated Mini App
            # requests must never repeat ALTER TABLE against an existing schema.
            cursor = await db.execute(
                """
                SELECT column_name FROM information_schema.columns
                WHERE table_schema = current_schema()
                  AND table_name = 'generation_tasks'
                  AND column_name IN (
                      'is_profile_visible', 'profile_published_at',
                      'feed_reference_selection', 'feed_repeat_reference_selection'
                  )
                """
            )
            existing = {str(row[0]) for row in await cursor.fetchall()}
            if all(name in existing for name, _ in migrations):
                _SCHEMA_READY_PATHS.add(database_path)
                return

        for column, statement in migrations:
            if postgres:
                if column in existing:
                    continue
                # New installs still receive the required columns, but only
                # genuinely missing columns require an exclusive DDL lock.
                await db.execute(
                    "DO $$ BEGIN " + statement
                    + "; EXCEPTION WHEN duplicate_column THEN NULL; END $$;"
                )
            else:
                try:
                    await db.execute(statement)
                except db_backend.OperationalError:
                    logger.debug("Publication scope column already exists: %s", statement)

        await db.execute(
            """
            UPDATE generation_tasks
            SET is_profile_visible = 1,
                profile_published_at = COALESCE(profile_published_at, feed_published_at, created_at)
            WHERE is_public_feed = 1
              AND COALESCE(is_profile_visible, 0) = 0
            """
        )
        try:
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_generation_tasks_profile "
                "ON generation_tasks(is_profile_visible, user_id, profile_published_at DESC, created_at DESC)"
            )
        except db_backend.OperationalError:
            logger.debug("Could not create publication profile index", exc_info=True)
        await db.commit()

    _SCHEMA_READY_PATHS.add(database_path)


def _generation_identifier(identifier: int | str) -> tuple[str, Any]:
    value = str(identifier or "").strip()
    if value.isdigit():
        return "gt.id = ?", int(value)
    return "gt.task_id = ?", value


async def _fetch_generation_with_author(
    identifier: int | str,
    *,
    user_id: int | None = None,
    require_profile_visible: bool = False,
) -> Any:
    await _ensure_publication_scope_schema()
    clause, value = _generation_identifier(identifier)
    where = [clause]
    params: list[Any] = [value]
    if user_id is not None:
        where.append("gt.user_id = ?")
        params.append(user_id)
    if require_profile_visible:
        where.append("(COALESCE(gt.is_profile_visible, 0) = 1 OR gt.is_public_feed = 1)")

    async with db_backend.connect(database.DATABASE_PATH, timeout=15) as db:
        db.row_factory = db_backend.Row
        cursor = await db.execute(
            f"""
            SELECT gt.*, u.telegram_id AS author_telegram_id,
                   u.username AS author_username,
                   u.first_name AS author_first_name,
                   u.last_name AS author_last_name,
                   u.referral_code AS author_referral_code,
                   u.photo_url AS author_photo_url,
                   (
                       SELECT COUNT(*)
                       FROM generation_tasks child
                       WHERE child.parent_generation_id = gt.id
                         AND child.status = 'completed'
                   ) AS remix_count,
                   (
                       SELECT COUNT(*)
                       FROM feed_comments fc
                       WHERE fc.generation_id = gt.id
                   ) AS comments_count
            FROM generation_tasks gt
            LEFT JOIN users u ON u.id = gt.user_id
            WHERE {' AND '.join(where)}
            LIMIT 1
            """,
            params,
        )
        return await cursor.fetchone()


async def get_publication_scope(identifier: int | str, user_id: int | None = None) -> str:
    row = await _fetch_generation_with_author(identifier, user_id=user_id)
    return _publication_scope_from_row(row)


async def _profile_card(
    identifier: int | str,
    *,
    viewer_user_id: int | None = None,
    require_visible: bool = True,
) -> dict[str, Any] | None:
    row = await _fetch_generation_with_author(
        identifier,
        require_profile_visible=require_visible,
    )
    if not row:
        return None
    from bot.trend_task_privacy import recipe_privacy_rows

    row = (await recipe_privacy_rows([row]))[0]
    card = await asyncio.to_thread(
        database._generation_row_to_card,
        dict(row),
        viewer_user_id=viewer_user_id,
        include_unavailable=True,
    )
    return _with_publication_scope(card, row)


async def get_user_profile_generations(
    user_id: int,
    limit: int = 120,
    offset: int = 0,
    *,
    include_unpublished_owned: bool = False,
    profile_visible_only: bool = True,
    include_unavailable: bool = False,
) -> list[dict[str, Any]]:
    await _ensure_publication_scope_schema()
    safe_limit = max(0, int(limit or 0))
    safe_offset = max(0, int(offset or 0))

    visibility_clause = "gt.is_public_feed = 1"
    if profile_visible_only:
        visibility_clause = "(COALESCE(gt.is_profile_visible, 0) = 1 OR gt.is_public_feed = 1)"
    if include_unpublished_owned:
        visibility_clause = "1=1"

    async with db_backend.connect(database.DATABASE_PATH, timeout=15) as db:
        db.row_factory = db_backend.Row
        query = f"""
            SELECT gt.*, u.telegram_id AS author_telegram_id,
                   u.username AS author_username,
                   u.first_name AS author_first_name,
                   u.last_name AS author_last_name,
                   u.referral_code AS author_referral_code,
                   u.photo_url AS author_photo_url,
                   (
                       SELECT COUNT(*)
                       FROM generation_tasks child
                       WHERE child.parent_generation_id = gt.id
                         AND child.status = 'completed'
                   ) AS remix_count,
                   (
                       SELECT COUNT(*)
                       FROM feed_comments fc
                       WHERE fc.generation_id = gt.id
                   ) AS comments_count
            FROM generation_tasks gt
            LEFT JOIN users u ON u.id = gt.user_id
            WHERE gt.user_id = ?
              AND gt.type IN ('image', 'video')
              AND gt.status = 'completed'
              AND gt.result_url IS NOT NULL
              AND {visibility_clause}
            ORDER BY COALESCE(
                gt.profile_published_at,
                gt.feed_published_at,
                gt.created_at
            ) DESC, gt.created_at DESC
            {"LIMIT ? OFFSET ?" if safe_limit else ""}
        """
        params: tuple[Any, ...] = (
            (user_id, safe_limit, safe_offset) if safe_limit else (user_id,)
        )
        cursor = await db.execute(query, params)
        rows = await cursor.fetchall()

    from bot.trend_task_privacy import recipe_privacy_rows

    rows = await recipe_privacy_rows(rows)
    cards = await database._serialize_feed_cards_nonblocking(
        rows, viewer_user_id=user_id, include_unavailable=include_unavailable
    )
    rows_by_id = {row["id"]: row for row in rows}
    return [_with_publication_scope(card, rows_by_id[card["id"]]) for card in cards]


async def share_to_feed_scoped(
    gen_id: int | str,
    user_id: int,
    *,
    prompt_visible: bool = False,
    references_visible: bool = False,
    reference_image_indices: list[int] | None = None,
    reference_video_indices: list[int] | None = None,
    repeat_reference_image_indices: list[int] | None = None,
    repeat_reference_video_indices: list[int] | None = None,
    allow_downstream: bool | None = None,
    automatic_repeat_selection: bool = False,
    blurred: bool | None = None,
    publication_scope: str = "feed",
    adult_content: bool = False,
    happywan_choice_fields: tuple[int, list[dict[str, Any]]] | None = None,
) -> dict[str, Any] | None:
    await _ensure_publication_scope_schema()
    legacy_card = await _ORIGINAL_SHARE_TO_FEED(
        gen_id,
        user_id,
        prompt_visible=prompt_visible,
        references_visible=references_visible,
        reference_image_indices=reference_image_indices,
        reference_video_indices=reference_video_indices,
        repeat_reference_image_indices=repeat_reference_image_indices,
        repeat_reference_video_indices=repeat_reference_video_indices,
        **({"allow_downstream": allow_downstream} if allow_downstream is not None else {}),
        **({"automatic_repeat_selection": True} if automatic_repeat_selection else {}),
        blurred=blurred,
        publication_scope=publication_scope,
        adult_content=adult_content,
        **({"happywan_choice_fields": happywan_choice_fields} if happywan_choice_fields is not None else {}),
    )
    if not legacy_card:
        return legacy_card

    # The underlying database write still returns the pre-scope card shape.
    # Re-read the row after publication so every caller receives authoritative
    # profile/feed flags regardless of import order or compatibility wrappers.
    identifier = legacy_card.get("id") or gen_id
    scoped_card = await _profile_card(
        identifier,
        viewer_user_id=user_id,
        require_visible=True,
    )
    return scoped_card or legacy_card


async def share_to_profile(
    gen_id: int | str,
    user_id: int,
    *,
    prompt_visible: bool = False,
    references_visible: bool = False,
    reference_image_indices: list[int] | None = None,
    reference_video_indices: list[int] | None = None,
    repeat_reference_image_indices: list[int] | None = None,
    repeat_reference_video_indices: list[int] | None = None,
    allow_downstream: bool | None = None,
    automatic_repeat_selection: bool = False,
    blurred: bool | None = None,
    happywan_choice_fields: tuple[int, list[dict[str, Any]]] | None = None,
) -> dict[str, Any] | None:
    await _ensure_publication_scope_schema()
    async with db_backend.connect(database.DATABASE_PATH, timeout=15) as db:
        db.row_factory = db_backend.Row
        from bot.services.wan3_prime_result_retention import lock_publication

        await lock_publication(db, gen_id, user_id)
        row = await database._fetch_generation_row(db, gen_id, user_id=user_id)
        if (
            not row
            or row["type"] not in database.FEED_PUBLIC_TYPES
            or row["status"] != "completed"
            or not row["result_url"]
            or not database._feed_result_urls(row)
        ):
            return None

        from bot.trend_task_privacy import recipe_privacy_rows

        row = (await recipe_privacy_rows([row]))[0]
        request_data = database._parse_json_dict(row["request_data"])
        image_candidates = database._feed_reference_image_candidates(request_data)
        video_candidates = database._feed_reference_video_candidates(request_data)
        image_indices = database._validated_reference_indices(
            reference_image_indices,
            len(image_candidates),
        )
        video_indices = database._validated_reference_indices(
            reference_video_indices,
            len(video_candidates),
        )
        selected_images = [
            image_candidates[index]
            for index in image_indices
            if database._is_feed_result_url_available(row, image_candidates[index])
        ]
        selected_videos = [
            video_candidates[index]
            for index in video_indices
            if database._is_feed_result_url_available(row, video_candidates[index])
        ]
        reference_selection = json.dumps(
            {"images": selected_images, "videos": selected_videos},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        if automatic_repeat_selection:
            defaults = database.generation_default_repeat_reference_indices(
                row, database.generation_publication_references(row),
            )
            repeat_reference_image_indices = defaults["images"]
            repeat_reference_video_indices = defaults.get("videos")
        repeat_reference_selection = database._repeat_reference_selection_for_publication(
            row,
            repeat_reference_image_indices,
            repeat_reference_video_indices,
            allow_downstream=allow_downstream,
        )
        from bot.repeat_personalization import validate_saved_catalog_slots

        if happywan_choice_fields is None:
            await validate_saved_catalog_slots(db, row, repeat_reference_selection)
        else:
            from bot.services.happywan_repeat_choices import (
                write_choices_in_publication,
            )

            actor_telegram_id, fields = happywan_choice_fields
            await write_choices_in_publication(
                db, row, repeat_reference_selection, actor_telegram_id=actor_telegram_id, fields=fields,
            )
        references_visible = bool(references_visible and (selected_images or selected_videos))

        result_urls = database._generation_result_urls(row)
        result_url = row["result_url"]
        result_urls_json = None
        if result_urls:
            from bot.services.feed_persist import persist_feed_result_urls

            persisted = await persist_feed_result_urls(result_urls)
            if persisted:
                result_url = persisted[0]
                result_urls_json = json.dumps(persisted, ensure_ascii=False)

        next_blurred = database.generation_feed_blurred(row) if blurred is None else bool(blurred)
        published_at = datetime.now(UTC).replace(tzinfo=None).isoformat(
            sep=" ", timespec="microseconds"
        )
        await db.execute(
            """
            UPDATE generation_tasks
            SET is_profile_visible = 1,
                is_public_feed = 0,
                profile_published_at = ?,
                feed_published_at = NULL,
                feed_prompt_visible = ?,
                feed_references_visible = ?,
                feed_reference_selection = ?,
                feed_repeat_reference_selection = ?,
                feed_blurred = ?,
                result_url = ?,
                result_urls = COALESCE(?, result_urls),
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (
                published_at,
                int(bool(prompt_visible)),
                int(bool(references_visible)),
                reference_selection,
                repeat_reference_selection,
                int(next_blurred),
                result_url,
                result_urls_json,
                row["id"],
            ),
        )
        await db.commit()
        internal_id = row["id"]

    return await _profile_card(internal_id, viewer_user_id=user_id)


async def _clear_repeat_fields_in_transaction(db, generation_id: int, actor_user_id: int) -> None:
    # Update existing configuration only; rotate the revision to defeat stale
    # publication compensation, even while the preview is disabled.
    if db_backend.is_postgres():
        await db.execute("SELECT id FROM generation_tasks WHERE id = ? FOR UPDATE", (generation_id,))
    await db.execute(
        """
        UPDATE generation_repeat_personalization
        SET fields_json = '[]', write_token = ?,
            updated_by_telegram_id = (SELECT telegram_id FROM users WHERE id = ?),
            updated_at = CURRENT_TIMESTAMP
        WHERE generation_id = ?
        """,
        (uuid.uuid4().hex, actor_user_id, generation_id),
    )


async def remove_from_feed_scoped(
    gen_id: int | str,
    user_id: int,
    *,
    allow_any_user: bool = False,
) -> bool:
    """Remove from discovery feed; owner keeps it in the profile, admin hides it fully."""
    await _ensure_publication_scope_schema()
    async with db_backend.connect(database.DATABASE_PATH, timeout=15) as db:
        db.row_factory = db_backend.Row
        row = await database._fetch_generation_row(
            db,
            gen_id,
            user_id=None if allow_any_user else user_id,
        )
        if not row:
            return False

        if allow_any_user:
            await _clear_repeat_fields_in_transaction(db, row["id"], user_id)
            await db.execute(
                """
                UPDATE generation_tasks
                SET is_public_feed = 0,
                    is_profile_visible = 0,
                    feed_published_at = NULL,
                    profile_published_at = NULL,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (row["id"],),
            )
        else:
            await db.execute(
                """
                UPDATE generation_tasks
                SET is_public_feed = 0,
                    is_profile_visible = 1,
                    feed_published_at = NULL,
                    profile_published_at = COALESCE(profile_published_at, CURRENT_TIMESTAMP),
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (row["id"],),
            )
        await db.commit()
        return True


async def remove_publication(gen_id: int | str, user_id: int) -> bool:
    await _ensure_publication_scope_schema()
    async with db_backend.connect(database.DATABASE_PATH, timeout=15) as db:
        db.row_factory = db_backend.Row
        row = await database._fetch_generation_row(db, gen_id, user_id=user_id)
        if not row:
            return False
        await _clear_repeat_fields_in_transaction(db, row["id"], user_id)
        revoked_grant = None
        if row["type"] == "video":
            # A typed tombstone also revokes historical publication selections;
            # a later legacy republish cannot resurrect the old retained slots.
            revoked_grant = json.dumps({"version": 1, "images": [], "videos": []})
        await db.execute(
            """
            UPDATE generation_tasks
            SET is_public_feed = 0,
                is_profile_visible = 0,
                feed_repeat_reference_selection = ?,
                feed_published_at = NULL,
                profile_published_at = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (revoked_grant, row["id"]),
        )
        await db.commit()
        return True


def _replace_publication_button(
    markup: InlineKeyboardMarkup,
    task_id: str | None,
    *,
    scope: str,
) -> InlineKeyboardMarkup:
    if not task_id:
        return markup
    # Publication state is edited through one stable action.  Showing the
    # current scope as a second action made the result keyboard look as if it
    # could create another publication instead of updating the existing one.
    label = "📤 Опубликовать"

    rows: list[list[InlineKeyboardButton]] = []
    replaced = False
    for row in markup.inline_keyboard:
        next_row: list[InlineKeyboardButton] = []
        for button in row:
            callback_data = str(button.callback_data or "")
            if callback_data.startswith(("feedpub_", "feedrm_", "pubscope_")):
                if not replaced:
                    next_row.append(
                        InlineKeyboardButton(
                            text=label,
                            callback_data=f"pubscope_{task_id}",
                        )
                    )
                    replaced = True
                # Drop every later legacy or already-normalized publication
                # action. The result markup may pass through this adapter more
                # than once while a message is refreshed.
            else:
                next_row.append(button)
        if next_row:
            rows.append(next_row)

    if not replaced:
        rows.insert(
            1 if rows else 0,
            [InlineKeyboardButton(text=label, callback_data=f"pubscope_{task_id}")],
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def get_image_result_keyboard_scoped(
    image_url: str,
    task_id: str | None = None,
    is_public_feed: bool = False,
    is_prompt_library: bool = False,
    *,
    telegram_photo_model: str | None = None,
):
    markup = _ORIGINAL_IMAGE_RESULT_KEYBOARD(
        image_url,
        task_id=task_id,
        is_public_feed=is_public_feed,
        is_prompt_library=is_prompt_library,
        **({"telegram_photo_model": telegram_photo_model} if telegram_photo_model else {}),
    )
    return _replace_publication_button(
        markup,
        task_id,
        scope="feed" if is_public_feed else "private",
    )


def get_video_result_keyboard_scoped(
    video_url: str,
    user_credits: int = 0,
    task_id: str | None = None,
    model: str | None = None,
    is_public_feed: bool = False,
):
    markup = _ORIGINAL_VIDEO_RESULT_KEYBOARD(
        video_url,
        user_credits=user_credits,
        task_id=task_id,
        model=model,
        is_public_feed=is_public_feed,
    )
    return _replace_publication_button(
        markup,
        task_id,
        scope="feed" if is_public_feed else "private",
    )


async def _task_and_user(callback: types.CallbackQuery, task_id: str):
    user = await database.get_or_create_user(callback.from_user.id)
    task = await database.get_generation_task_payload(task_id, user_id=user.id)
    return user, task


def _task_result_markup(task: dict[str, Any], scope: str, message=None) -> InlineKeyboardMarkup:
    task_id = str(task.get("task_id") or "")
    is_public = scope == "feed"
    if str(task.get("type") or "") == "video":
        markup = get_video_result_keyboard_scoped(
            str(task.get("result_url") or ""),
            task_id=task_id,
            model=str(task.get("model") or ""),
            is_public_feed=is_public,
        )
    else:
        from bot.services.telegram_photo_share import retain_photo_model

        markup = get_image_result_keyboard_scoped(
            str(task.get("result_url") or ""),
            task_id=task_id,
            is_public_feed=is_public,
            is_prompt_library=bool(task.get("is_prompt_library")),
            telegram_photo_model=retain_photo_model(message, task.get("model") or task.get("preset_id")),
        )
    return _replace_publication_button(markup, task_id, scope=scope)


async def _refresh_result_markup(callback: types.CallbackQuery, task: dict[str, Any], scope: str) -> None:
    try:
        await callback.message.edit_reply_markup(reply_markup=_task_result_markup(task, scope, callback.message))
    except (AttributeError, TelegramBadRequest, TypeError):
        logger.debug("Could not refresh publication result keyboard", exc_info=True)


def _invalidate_publication_caches() -> None:
    common_module = sys.modules.get("bot.handlers.common")
    if not common_module:
        return
    invalidator = getattr(common_module, "_invalidate_feed_and_profile_caches", None)
    if callable(invalidator):
        invalidator()


def _profile_blur_keyboard(task_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="👁 Без blur",
                    callback_data=f"profileblur_0_{task_id}",
                ),
                InlineKeyboardButton(
                    text="🙈 С blur",
                    callback_data=f"profileblur_1_{task_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="◀️ Назад",
                    callback_data=f"pubscope_{task_id}",
                )
            ],
        ]
    )


def _feed_confirmation_components(
    task_id: str,
) -> tuple[str, InlineKeyboardMarkup]:
    """Build the mandatory feed privacy confirmation with safe defaults."""
    from bot.handlers.generation import (
        _feed_publication_keyboard,
        _feed_publication_text,
    )

    return _feed_publication_text(), _feed_publication_keyboard(
        task_id,
        prompt_visible=False,
        references_visible=False,
        blurred=False,
    )


@router.callback_query(F.data.startswith("pubscope_"))
async def choose_publication_scope(callback: types.CallbackQuery):
    task_id = (callback.data or "").replace("pubscope_", "", 1)
    user, task = await _task_and_user(callback, task_id)
    if not task:
        await callback.answer("Генерация не найдена", show_alert=True)
        return
    scope = await get_publication_scope(task_id, user.id)

    rows: list[list[InlineKeyboardButton]] = []
    if scope != "feed":
        rows.append([InlineKeyboardButton(text="🌐 В общую ленту", callback_data=f"feedpub_{task_id}")])
    rows.append([InlineKeyboardButton(text="👤 Только в мой профиль", callback_data=f"profilepub_{task_id}")])
    if scope != "private":
        rows.append([InlineKeyboardButton(text="🗑 Убрать публикацию", callback_data=f"profilehide_{task_id}")])
    rows.append([InlineKeyboardButton(text="◀️ Назад", callback_data=f"pubcancel_{task_id}")])

    markup = InlineKeyboardMarkup(inline_keyboard=rows)
    message = callback.message
    if message is None or isinstance(message, types.InaccessibleMessage):
        # Telegram may deliver a callback for an old result without an editable
        # Message. Reopen the already-authorized owner's menu only in their DM.
        chat = getattr(message, "chat", None)
        actor_id = callback.from_user.id
        if getattr(chat, "type", None) != "private" or chat.id != actor_id:
            await callback.answer("Откройте результат в личном чате с ботом.", show_alert=True)
            return
        try:
            await callback.bot.send_message(
                chat_id=actor_id,
                text="Выберите, где опубликовать работу:",
                reply_markup=markup,
            )
        except (TelegramBadRequest, TelegramForbiddenError):
            await callback.answer("Откройте результат в личном чате с ботом.", show_alert=True)
            return
    else:
        await message.edit_reply_markup(reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data.startswith("feedpub_"))
async def publish_to_public_feed(callback: types.CallbackQuery):
    task_id = (callback.data or "").replace("feedpub_", "", 1)
    _user, task = await _task_and_user(callback, task_id)
    if not task:
        await callback.answer("Генерация не найдена", show_alert=True)
        return
    text, markup = _feed_confirmation_components(task_id)
    await callback.message.answer(
        text,
        parse_mode="HTML",
        reply_markup=markup,
    )
    await callback.answer("Настройте видимость и подтвердите публикацию")


@router.callback_query(F.data.startswith("profilepub_"))
async def publish_only_to_profile(callback: types.CallbackQuery):
    task_id = (callback.data or "").replace("profilepub_", "", 1)
    _user, task = await _task_and_user(callback, task_id)
    if not task:
        await callback.answer("Генерация не найдена", show_alert=True)
        return
    await callback.message.edit_reply_markup(
        reply_markup=_profile_blur_keyboard(task_id)
    )
    await callback.answer("Выберите, блюрить публикацию или нет")


@router.callback_query(F.data.startswith("profileblur_"))
async def publish_only_to_profile_with_blur(callback: types.CallbackQuery):
    payload = (callback.data or "").replace("profileblur_", "", 1)
    blur_value, separator, task_id = payload.partition("_")
    if not separator or blur_value not in {"0", "1"} or not task_id:
        await callback.answer("Некорректный выбор blur", show_alert=True)
        return
    user, task = await _task_and_user(callback, task_id)
    if not task:
        await callback.answer("Генерация не найдена", show_alert=True)
        return
    blurred = blur_value == "1"
    card = await share_to_profile(task_id, user.id, blurred=blurred, automatic_repeat_selection=True)
    if not card:
        await callback.answer("Не удалось добавить в профиль", show_alert=True)
        return
    _invalidate_publication_caches()
    task["is_public_feed"] = False
    task["is_profile_visible"] = True
    await _refresh_result_markup(callback, task, "profile")
    from bot.handlers.generation import (
        _published_feed_bot_link,
        _published_feed_link,
        _published_feed_link_keyboard,
    )

    me = await callback.bot.get_me()
    publication_url = _published_feed_link(me.username, card)
    publication_bot_url = _published_feed_bot_link(me.username, card)
    await callback.message.answer(
        "✅ Работа добавлена в ваш профиль.\n\n"
        f"🔗 Ссылка на работу:\n{publication_url}",
        reply_markup=_published_feed_link_keyboard(
            publication_url,
            publication_bot_url,
            card["id"] if not card.get("feed_blurred") else None,
        ),
        disable_web_page_preview=True,
    )
    await callback.answer(
        "Добавлено в профиль с blur — ссылка отправлена"
        if blurred
        else "Добавлено в профиль — ссылка отправлена"
    )


@router.callback_query(F.data.startswith("feedrm_"))
async def downgrade_feed_to_profile(callback: types.CallbackQuery):
    task_id = (callback.data or "").replace("feedrm_", "", 1)
    user, task = await _task_and_user(callback, task_id)
    if not task:
        await callback.answer("Генерация не найдена", show_alert=True)
        return
    removed = await remove_from_feed_scoped(task_id, user.id)
    if not removed:
        await callback.answer("Публикация не найдена", show_alert=True)
        return
    _invalidate_publication_caches()
    task["is_public_feed"] = False
    task["is_profile_visible"] = True
    await _refresh_result_markup(callback, task, "profile")
    await callback.answer("Убрано из ленты, оставлено в профиле")


@router.callback_query(F.data.startswith("profilehide_"))
async def hide_publication(callback: types.CallbackQuery):
    task_id = (callback.data or "").replace("profilehide_", "", 1)
    user, task = await _task_and_user(callback, task_id)
    if not task:
        await callback.answer("Генерация не найдена", show_alert=True)
        return
    removed = await remove_publication(task_id, user.id)
    if not removed:
        await callback.answer("Публикация не найдена", show_alert=True)
        return
    _invalidate_publication_caches()
    task["is_public_feed"] = False
    task["is_profile_visible"] = False
    await _refresh_result_markup(callback, task, "private")
    await callback.answer("Публикация скрыта")


@router.callback_query(F.data.startswith("pubcancel_"))
async def cancel_publication_scope(callback: types.CallbackQuery):
    task_id = (callback.data or "").replace("pubcancel_", "", 1)
    user, task = await _task_and_user(callback, task_id)
    if not task:
        await callback.answer("Генерация не найдена", show_alert=True)
        return
    scope = await get_publication_scope(task_id, user.id)
    await _refresh_result_markup(callback, task, scope)
    await callback.answer()


def install_common_publication_scope_compat(common_module) -> None:
    global _COMMON_PATCHED
    if _COMMON_PATCHED:
        return
    original_builder = getattr(common_module, "_build_feed_keyboard", None)
    if not callable(original_builder):
        return

    async def scoped_builder(*args, **kwargs):
        card = kwargs.get("card")
        if card is None and len(args) > 1:
            card = args[1]
        markup = await original_builder(*args, **kwargs)
        if not card or str(card.get("publication_scope") or "feed") == "feed":
            return markup

        filtered_rows: list[list[InlineKeyboardButton]] = []
        for row in markup.inline_keyboard:
            filtered: list[InlineKeyboardButton] = []
            for button in row:
                callback_data = str(button.callback_data or "")
                text = str(button.text or "")
                if callback_data.startswith(("bfl:", "bflp:", "bfs:", "bfr:", "repeat_image_")):
                    continue
                if "Повторить" in text or "Ссылка на пост" in text or text.startswith("❤️"):
                    continue
                filtered.append(button)
            if filtered:
                filtered_rows.append(filtered)
        return InlineKeyboardMarkup(inline_keyboard=filtered_rows)

    common_module._build_feed_keyboard = scoped_builder
    _COMMON_PATCHED = True


def _validate_catalog_publication(source, fields, image_indices, video_indices):
    if source.get("type") != "video" or not any(field.get("image_choices") for field in fields):
        return
    from bot.repeat_personalization import validate_catalog_slots

    grant = database._repeat_reference_selection_for_publication(
        source, image_indices, video_indices,
    )
    validate_catalog_slots(source, fields, grant)


async def _miniapp_generation_share_scoped(module, request):
    repeat_rollback = None

    async def rollback_repeat_change():
        nonlocal repeat_rollback
        if repeat_rollback is None:
            return
        rollback_module, generation_id, expected_token, previous_fields, actor_id = repeat_rollback
        repeat_rollback = None
        try:
            await rollback_module.restore_repeat_fields_if_current(
                generation_id,
                expected_token=expected_token,
                previous_fields=previous_fields,
                actor_telegram_id=actor_id,
            )
        except Exception:
            logger.exception(
                "Failed to restore repeat personalization after publication failure: generation_id=%s",
                generation_id,
            )

    try:
        body = await module._miniapp_payload(request)
        init_data = body.get("init_data", "")
        gen_id = body.get("gen_id") or body.get("task_id") or body.get("feed_id")
        scope = str(body.get("publication_scope") or body.get("scope") or "feed").strip().lower()
        prompt_visible = module._payload_bool(
            body.get("prompt_visible", body.get("feed_prompt_visible")),
            False,
        )
        references_visible = module._payload_bool(
            body.get("references_visible", body.get("feed_references_visible")),
            False,
        )
        reference_image_indices = module._optional_reference_indices(
            body,
            "reference_image_indices",
        )
        reference_video_indices = module._optional_reference_indices(
            body,
            "reference_video_indices",
        )
        repeat_reference_image_indices = module._optional_reference_indices(
            body, "repeat_reference_image_indices",
        )
        repeat_reference_video_indices = module._optional_reference_indices(
            body, "repeat_reference_video_indices",
        )
        allow_downstream = body.get("allow_downstream_repeat")
        downstream_options = {"allow_downstream": allow_downstream} if type(allow_downstream) is bool else {}
        blurred = None
        if "blurred" in body or "feed_blurred" in body:
            blurred = module._payload_bool(
                body.get("blurred", body.get("feed_blurred")),
                False,
            )

        telegram_id, ctx = await module._get_user_context(
            request.app,
            init_data,
            body.get("start_param_fallback"),
        )
        user_id = ctx["user"].id
        owner_task = None
        pending_repeat_fields = None
        happywan_publication = None
        prefetched_bot_username = None

        if "repeat_user_fields" in body:
            if scope in {"private", "none", "hidden"}:
                return module.web.json_response(
                    {"ok": False, "error": "Параметры повтора нельзя менять при снятии публикации"},
                    status=400,
                )
            if not module._repeat_personalization_allowed(telegram_id):
                return module.web.json_response(
                    {"ok": False, "error": "Настройка повторов сейчас недоступна. Попробуйте позже."},
                    status=403,
                )
            owner_task = await database.get_generation_task_payload(gen_id, user_id=user_id)
            if not owner_task:
                return module.web.json_response(
                    {"ok": False, "error": "Задача не найдена"}, status=404,
                )
            source_prompt = str(owner_task.get("prompt") or "").strip()
            if not source_prompt:
                return module.web.json_response(
                    {"ok": False, "error": "Для этой работы пока нельзя настроить изменение текста"}, status=400,
                )
            from bot.repeat_personalization import (
                public_enabled,
                repeat_image_mode_supported,
            )

            generation_id = int(owner_task["id"])
            happywan = owner_task.get("model") in {"happywan", "happywan_prime"}
            fields_payload = body.get("repeat_user_fields")
            if happywan:
                from bot.services.happywan_repeat_choices import prepare_author_choices

                fields_payload = await prepare_author_choices(
                    fields_payload, source_id=generation_id, actor_telegram_id=telegram_id,
                )
                pending_repeat_fields = module.normalize_repeat_fields(
                    fields_payload, prompt=source_prompt, allow_happywan_choices=True,
                )
            else:
                pending_repeat_fields = module.normalize_repeat_fields(fields_payload, prompt=source_prompt)
            if any(field.get("image_choices") for field in pending_repeat_fields) and (
                not repeat_image_mode_supported(owner_task) or (happywan and not public_enabled())
            ):
                return module.web.json_response({"ok": False, "error": "Изображения вариантов недоступны в режиме этой работы. Используйте режим референсов."}, status=400)
            _validate_catalog_publication(
                owner_task, pending_repeat_fields,
                repeat_reference_image_indices, repeat_reference_video_indices,
            )
            if happywan:
                # The link metadata dependency must not fail after committing the
                # publication, fields and assets of a previously private work.
                prefetched_bot_username = (await request.app["bot"].get_me()).username or ""
                happywan_publication = {"happywan_choice_fields": (telegram_id, pending_repeat_fields)}
            else:
                if pending_repeat_fields:
                    write_token, previous_fields = await module.save_repeat_fields(
                        generation_id,
                        pending_repeat_fields,
                        actor_telegram_id=telegram_id,
                    )
                else:
                    write_token, previous_fields = await module.clear_repeat_fields(
                        generation_id,
                        actor_telegram_id=telegram_id,
                    )
                repeat_rollback = (
                    module, generation_id, write_token, previous_fields, telegram_id,
                )

        if ("repeat_user_fields" not in body and scope not in {"private", "none", "hidden"}
                and (repeat_reference_image_indices is not None or repeat_reference_video_indices is not None)):
            owner_task = await database.get_generation_task_payload(gen_id, user_id=user_id)
            if owner_task and owner_task.get("type") == "video":
                from bot.repeat_personalization import get_repeat_fields

                _validate_catalog_publication(
                    owner_task, await get_repeat_fields(int(owner_task["id"])),
                    repeat_reference_image_indices, repeat_reference_video_indices,
                )

        async def finish_repeat_change(card):
            nonlocal repeat_rollback
            repeat_rollback = None
            if pending_repeat_fields:
                card["repeat_user_fields"] = module.public_repeat_fields(pending_repeat_fields)
            elif pending_repeat_fields == []:
                card.pop("repeat_user_fields", None)
            return card

        async def with_publication_link(card):
            username = prefetched_bot_username
            if username is None:
                username = (await request.app["bot"].get_me()).username
            referral_code = str(card.get("author_referral_code") or "").strip().upper()
            link_kwargs = module._miniapp_link_kwargs(ctx)
            card["publication_link"] = (
                module.build_feed_link(
                    username,
                    card["id"],
                    referral_code,
                    **link_kwargs,
                )
                if username or link_kwargs.get("platform") == "vk"
                else module.config.mini_app_url
            )
            if link_kwargs.get("platform") != "vk":
                card["repeat_share_url"] = telegram_repeat_share_url(username, card["id"], referral_code)
                if username and not card.get("feed_blurred") and card.get("gen_type") in {"image", "video"}:
                    card["telegram_post_share_url"] = bot_start_link(username, f"sharepost_{card['id']}")
            return card

        if scope == "profile":
            card = await share_to_profile(
                gen_id,
                user_id,
                prompt_visible=prompt_visible,
                references_visible=references_visible,
                reference_image_indices=reference_image_indices,
                reference_video_indices=reference_video_indices,
                repeat_reference_image_indices=repeat_reference_image_indices,
                repeat_reference_video_indices=repeat_reference_video_indices,
                blurred=blurred,
                **downstream_options,
                **(happywan_publication or {}),
            )
            if not card:
                await rollback_repeat_change()
                return module.web.json_response(
                    {"ok": False, "error": "Нельзя добавить эту генерацию в профиль"},
                    status=403,
                )
            card = await with_publication_link(card)
            card = await finish_repeat_change(card)
            _invalidate_publication_caches()
            return module.web.json_response(
                {"ok": True, "feed_item": card, "publication_scope": "profile"}
            )

        if scope in {"private", "none", "hidden"}:
            removed = await remove_publication(gen_id, user_id)
            _invalidate_publication_caches()
            return module.web.json_response(
                {"ok": True, "removed": removed, "publication_scope": "private"}
            )

        card = await share_to_feed_scoped(
            gen_id,
            user_id,
            prompt_visible=prompt_visible,
            references_visible=references_visible,
            reference_image_indices=reference_image_indices,
            reference_video_indices=reference_video_indices,
            repeat_reference_image_indices=repeat_reference_image_indices,
            repeat_reference_video_indices=repeat_reference_video_indices,
            blurred=blurred,
            **downstream_options,
            **(happywan_publication or {}),
        )
        if not card:
            await rollback_repeat_change()
            return module.web.json_response(
                {"ok": False, "error": "Нельзя опубликовать эту генерацию в ленту"},
                status=403,
            )
        card = await with_publication_link(card)
        card = await finish_repeat_change(card)
        _invalidate_publication_caches()
        return module.web.json_response(
            {"ok": True, "feed_item": card, "publication_scope": "feed"}
        )
    except ValueError as error:
        await rollback_repeat_change()
        return module.web.json_response({"ok": False, "error": str(error)}, status=400)
    except Exception as error:  # noqa: BLE001 - API boundary converts unexpected failures to JSON
        await rollback_repeat_change()
        return module._miniapp_error_response(
            error,
            log_message="Mini App scoped generation publication failed",
        )


def _patch_miniapp_module(module) -> None:
    async def scoped_generation_share(request):
        return await _miniapp_generation_share_scoped(module, request)

    module.miniapp_generation_share = scoped_generation_share


class _MiniappPatchLoader(importlib.abc.Loader):
    def __init__(self, original_loader):
        self.original_loader = original_loader

    def create_module(self, spec):
        creator = getattr(self.original_loader, "create_module", None)
        return creator(spec) if callable(creator) else None

    def exec_module(self, module):
        self.original_loader.exec_module(module)
        _patch_miniapp_module(module)


class _MiniappPatchFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname != "bot.miniapp":
            return None
        try:
            sys.meta_path.remove(self)
        except ValueError:
            pass
        spec = importlib.machinery.PathFinder.find_spec(fullname, path)
        if spec and spec.loader:
            spec.loader = _MiniappPatchLoader(spec.loader)
        return spec


def _install_miniapp_import_hook() -> None:
    global _MINIAPP_HOOK_INSTALLED
    if _MINIAPP_HOOK_INSTALLED:
        return
    loaded = sys.modules.get("bot.miniapp")
    if loaded is not None:
        _patch_miniapp_module(loaded)
    else:
        sys.meta_path.insert(0, _MiniappPatchFinder())
    _MINIAPP_HOOK_INSTALLED = True


def install_publication_scope_compat() -> None:
    global _INSTALLED
    if _INSTALLED:
        return

    database._generation_row_to_card = _generation_row_to_card_scoped
    database.share_to_feed = share_to_feed_scoped
    database.remove_from_feed = remove_from_feed_scoped
    database.get_user_feed_generations = get_user_profile_generations

    keyboards.get_image_result_keyboard = get_image_result_keyboard_scoped
    keyboards.get_video_result_keyboard = get_video_result_keyboard_scoped

    _install_miniapp_import_hook()
    _INSTALLED = True
