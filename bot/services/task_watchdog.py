"""Task watchdog: фоновый процесс для обработки зависших задач генерации.

Сканирует generation_tasks в статусе 'pending'/'processing' старше N минут,
пытается запросить статус у провайдера через API,
и переводит в failed с возвратом credits, если задача не имеет финального статуса.

Запускается как asyncio task при старте бота (main.py:701).
"""

import asyncio
import json
import logging
import math
from typing import Any, Dict, Optional

from bot import db as db_backend
from bot.config import config
from bot.database import DATABASE_PATH, cleanup_stale_local_generation_tasks
from bot.services.delivery_state import retryable_result_sql

logger = logging.getLogger(__name__)

# Конфигурация
WATCHDOG_INTERVAL_SECONDS = 60  # быстро подхватываем webhook-race после рестарта
STUCK_THRESHOLD_MINUTES = 2  # provider уже мог завершить задачу, но webhook потеряться
MAX_STUCK_MINUTES = 120  # принудительно failed через 2 часа
LOCAL_ORPHAN_MAX_AGE_SECONDS = 15 * 60  # локальная задача без provider id



async def get_stuck_tasks(minutes: int = STUCK_THRESHOLD_MINUTES) -> list[Dict[str, Any]]:
    """Возвращает provider-задачи, созданные больше N минут назад.

    Cutoff считается часами самой БД. PostgreSQL хранит created_at как
    timestamp without time zone в timezone сессии, поэтому Python
    datetime.utcnow() может сдвигать окно и полностью отключать recovery.
    """
    safe_minutes = max(0, int(minutes))
    if db_backend.is_postgres():
        age_expr = "EXTRACT(EPOCH FROM (CURRENT_TIMESTAMP - created_at)) / 60.0"
    else:
        age_expr = "(julianday(CURRENT_TIMESTAMP) - julianday(created_at)) * 1440.0"

    retryable_result = retryable_result_sql(postgres=db_backend.is_postgres())
    async with db_backend.connect(DATABASE_PATH) as db:
        db.row_factory = db_backend.Row
        cursor = await db.execute(
            f"""
            SELECT id, user_id, task_id, model,
                   prompt, cost, request_data, created_at, status, result_url,
                   {age_expr} AS watchdog_age_minutes
            FROM generation_tasks
            WHERE (status IN ('pending', 'processing') OR {retryable_result})
              AND task_id NOT LIKE 'img_%'
              AND task_id NOT LIKE 'video_repeat_receipt_%'
              AND task_id NOT LIKE 'wan3_%'
              AND substr(task_id, 1, 5) <> 'wan3_'
              AND substr(task_id, 1, 7) <> 'kling4_'
              AND {age_expr} >= ?
            ORDER BY COALESCE(updated_at, created_at) ASC
            LIMIT 50
            """,
            (safe_minutes,),
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]


async def check_task_with_provider(
    external_task_id: str,
    service_name: str,
) -> Optional[str]:
    """Пытается запросить статус задачи у провайдера.

    Возвращает статус ('completed', 'failed') или None если не удалось.
    """
    if not external_task_id or not service_name:
        return None

    normalized_service = str(service_name or "").strip().lower()

    try:
        if "kling" in normalized_service:
            from bot.services.kling_service import kling_service
            result = await kling_service.get_task_status(external_task_id)
            if result:
                status = (result.get("data") or {}).get("status") or result.get("status")
                if status and str(status).lower() in ("success", "completed", "done"):
                    return "completed"
                if status and str(status).lower() in ("failed", "error", "rejected"):
                    return "failed"
        elif "veo" in normalized_service:
            from bot.services.veo_service import veo_service
            result = await veo_service.get_task(external_task_id)
            # Veo возвращает результат асинхронно — polling вряд ли поможет
            return None
        elif "seedance" in normalized_service:
            from bot.services.kie_market_service import kie_market_service
            result = await kie_market_service.get_task_status(external_task_id)
            if result:
                status = result.get("state") or result.get("status")
                if status and str(status).lower() in ("success", "completed", "done"):
                    return "completed"
                if status and str(status).lower() in ("failed", "fail", "error", "rejected"):
                    return "failed"
        elif "seedream" in normalized_service:
            from bot.services.seedream_service import seedream_service
            result = await seedream_service.get_task_status(external_task_id)
            if result:
                status = (result.get("data") or {}).get("status") or result.get("state") or result.get("status")
                if status and str(status).lower() in ("success", "completed", "done"):
                    return "completed"
                if status and str(status).lower() in ("failed", "error", "rejected"):
                    return "failed"
        elif normalized_service in {"wan27", "wan_27"} or (
            "wan" in normalized_service and "2-7" in normalized_service
        ):
            from bot.services.wan27_service import wan27_service
            result = await wan27_service.get_task_status(external_task_id)
            if result:
                status = (result.get("data") or {}).get("status") or result.get("state") or result.get("status")
                if status and str(status).lower() in ("success", "completed", "done"):
                    return "completed"
                if status and str(status).lower() in ("failed", "error", "rejected"):
                    return "failed"
        elif normalized_service in {
            "nano-banana-2-lite",
            "nano_banana_2_lite",
            "banana_2_lite",
            "flux_pro",
            "gpt-image-2",
            "gpt_image_2",
            "grok_imagine",
            "grok_imagine_v15",
            "motion_control_v26",
            "motion_control_v30",
            "v3_std",
            "v3_pro",
        }:
            from bot.services.kie_market_service import kie_market_service
            result = await kie_market_service.get_task_status(external_task_id)
            if result:
                status = result.get("state") or result.get("status")
                if status and str(status).lower() in ("success", "completed", "done"):
                    return "completed"
                if status and str(status).lower() in ("failed", "fail", "error", "rejected"):
                    return "failed"
        elif normalized_service in {"banana_3", "nano-banana-3"}:
            from bot.services.neironych_nano_banana_provider import (
                nano_banana_3_provider,
            )

            result = await nano_banana_3_provider.get_task_status(external_task_id)
            if result and result.get("status") in {"completed", "failed"}:
                return result["status"]
        elif normalized_service in {"banana_2", "banana_2_classic", "nano-banana-2", "nano_banana_2"}:
            from bot.services.nano_banana_2_service import nano_banana_2_service
            result = await nano_banana_2_service.get_task_status(external_task_id)
            if result:
                status = result.get("state") or result.get("status")
                if status and str(status).lower() in ("success", "completed", "done"):
                    return "completed"
                if status and str(status).lower() in ("failed", "error", "rejected", "fail"):
                    return "failed"
        elif normalized_service in {"banana_pro", "nanobanana", "nano-banana-pro", "nano_banana_pro"}:
            from bot.services.nano_banana_pro_service import nano_banana_pro_service
            result = await nano_banana_pro_service.get_task_status(external_task_id)
            if result:
                status = result.get("state") or result.get("status")
                if status and str(status).lower() in ("success", "completed", "done"):
                    return "completed"
                if status and str(status).lower() in ("failed", "error", "rejected", "fail"):
                    return "failed"
    except Exception:
        logger.debug(
            "Watchdog: failed to check task %s with provider %s",
            external_task_id,
            service_name,
            exc_info=True,
        )
    return None


async def _is_admin_user(db: db_backend.Connection, user_id: int) -> bool:
    cursor = await db.execute(
        "SELECT telegram_id FROM users WHERE id = ? LIMIT 1",
        (user_id,),
    )
    row = await cursor.fetchone()
    if not row:
        return False
    raw_telegram_id = row["telegram_id"] if hasattr(row, "keys") else row[0]
    try:
        return config.is_admin(int(raw_telegram_id))
    except (TypeError, ValueError):
        return False


async def force_fail_task(
    task_id: int,
    user_id: int,
    cost: float,
    *,
    expected_provider_task_id: str | None = None,
    provider_confirmed_failed: bool = False,
) -> bool:
    """Переводит задачу в failed и возвращает только реально списанные credits."""
    async with db_backend.connect(DATABASE_PATH) as db:
        db.row_factory = db_backend.Row
        provider_guard = " AND task_id = ?" if expected_provider_task_id is not None else ""
        parameters = (task_id, expected_provider_task_id) if provider_guard else (task_id,)
        cursor = await db.execute(
            """
            UPDATE generation_tasks
            SET status = 'failed',
                completed_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND status IN ('pending', 'processing')
              AND task_id NOT LIKE 'video_repeat_receipt_%'
              AND task_id NOT LIKE 'wan3_%'
              AND substr(task_id, 1, 5) <> 'wan3_'
              AND substr(task_id, 1, 7) <> 'kling4_'
            """ + provider_guard + " RETURNING request_data, task_id",
            parameters,
        )
        existing = await cursor.fetchone()
        if not existing:
            return False

        returned = dict(existing) if hasattr(existing, "keys") else {}
        if not provider_confirmed_failed and returned.get("task_id"):
            # The generation row stays locked until we decide whether a refund is safe.
            from bot.services.seedance_provider_fallback import (
                unresolved_in_transaction,
            )

            if await unresolved_in_transaction(db, returned["task_id"]):
                await db.rollback()
                logger.info("Watchdog preserves unresolved Seedance fallback: task_id=%s", returned["task_id"])
                return False

        # UPDATE acquires the row lock before RETURNING the current marker.
        # A webhook refund committed while we waited is visible here.
        raw_request = existing["request_data"] if hasattr(existing, "keys") else existing[0]
        try:
            request_data = json.loads(raw_request) if isinstance(raw_request, str) else raw_request
        except (TypeError, json.JSONDecodeError):
            request_data = {}
        if not isinstance(request_data, dict):
            request_data = {}

        motion_receipt_id = request_data.get("motion_launch_receipt_id")
        if motion_receipt_id and not provider_confirmed_failed:
            # Age, lookup outage and unknown status are not provider rejection.
            await db.rollback()
            return False

        # Webhook refunds and the watchdog share this row-level transaction.
        # Explicit billing markers take precedence over a legacy/non-zero cost:
        # admin/test tasks may retain a nominal quote but were never charged.
        already_refunded = bool(request_data.get("refund_claimed"))
        refund_disabled = (
            request_data.get("admin_free") is True
            or request_data.get("charged") is False
            or request_data.get("refund_on_failure") is False
        )
        admin_user = False
        locked_quote = request_data.get("billing_quote")
        if motion_receipt_id:
            locked_quote = request_data.get("motion_quote")
        has_locked_quote = (
            isinstance(locked_quote, dict)
            # Ordinary video quotes gained v2 for verified input seconds.
            # Freeze their accepted charge exactly like v1. Motion v2 is
            # governed by its own receipt comparison below.
            and locked_quote.get("version") in ((2,) if motion_receipt_id else (1, 2))
            and isinstance(locked_quote.get("charge_cost"), (int, float))
            and not isinstance(locked_quote.get("charge_cost"), bool)
            and math.isfinite(locked_quote["charge_cost"])
            and locked_quote["charge_cost"] >= 0
        )
        if motion_receipt_id:
            motion_row = await (await db.execute(
                "UPDATE motion_launch_receipts SET phase = 'provider_failed', refunded = 1, "
                "updated_at = CURRENT_TIMESTAMP WHERE receipt_id = ? AND user_id = ? "
                "AND provider_task_id = (SELECT task_id FROM generation_tasks WHERE id = ?) "
                "AND phase = 'accepted' AND refunded = 0 RETURNING charged_cost",
                (motion_receipt_id, user_id, task_id),
            )).fetchone()
            if not motion_row or not has_locked_quote:
                await db.rollback()
                return False
            receipt_charge = float(motion_row["charged_cost"])
            if receipt_charge != float(locked_quote["charge_cost"]):
                await db.rollback()
                return False
        if has_locked_quote:
            # A later role/profile/price change cannot alter an accepted debit.
            cost = float(locked_quote["charge_cost"])
        if cost and cost > 0 and not already_refunded and not refund_disabled and not has_locked_quote:
            admin_user = await _is_admin_user(db, user_id)
            refund_disabled = admin_user
        should_refund = bool(
            cost
            and cost > 0
            and not already_refunded
            and not refund_disabled
        )
        if should_refund:
            credit_cursor = await db.execute(
                "UPDATE users SET credits = credits + ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (cost, user_id),
            )
            if int(credit_cursor.rowcount or 0) != 1:
                raise RuntimeError(f"Refund user missing for task {task_id}")
            request_data["refund_claimed"] = True
            request_data["refund_state"] = "refunded"
            await db.execute(
                "UPDATE generation_tasks SET request_data = ? WHERE id = ?",
                (json.dumps(request_data, ensure_ascii=False), task_id),
            )

        await db.commit()
        logger.info(
            "Task failure committed: task_id=%s provider_task_id=%s "
            "refunded_credits=%s refund_disabled=%s admin_user=%s",
            task_id,
            expected_provider_task_id,
            cost if should_refund else 0,
            refund_disabled,
            admin_user,
        )
        return True


async def _notify_failed_recovery(on_failed, task: dict[str, Any], task_id: int) -> None:
    if on_failed is None:
        return
    try:
        await on_failed(task)
    except Exception:
        logger.exception(
            "Watchdog: failed-task notification callback failed for task %s",
            task_id,
        )


async def run_watchdog_cycle(on_completed=None, on_failed=None) -> int:
    """Один цикл watchdog: восстанавливает orphan и зависшие provider-задачи.

    Returns: количество переведённых в failed задач.
    """
    from bot.partner_policy import reconcile_pending_invite_bonuses

    await reconcile_pending_invite_bonuses()
    from bot.handlers.motion_launch import recover_accepted_motion

    try:
        await recover_accepted_motion()
    except Exception as exc:  # noqa: BLE001 - Motion recovery must not stop unrelated watchdog work
        logger.error("Motion accepted recovery deferred: error_type=%s", type(exc).__name__)
    orphan_stats = await cleanup_stale_local_generation_tasks(
        max_age_seconds=LOCAL_ORPHAN_MAX_AGE_SECONDS
    )
    recovered = int(orphan_stats.get("failed_count") or 0)
    if recovered:
        logger.warning(
            "Watchdog: recovered %s local orphan task(s), refunded_credits=%s",
            recovered,
            orphan_stats.get("refunded_credits", 0.0),
        )

    stuck = await get_stuck_tasks(STUCK_THRESHOLD_MINUTES)
    if not stuck:
        return recovered

    for task in stuck:
        tid = task["id"]
        uid = task["user_id"]
        model = task.get("model") or ""
        raw_request = task.get("request_data") or "{}"
        cost = float(task.get("cost") or 0)
        try:
            task_age_minutes = float(task.get("watchdog_age_minutes") or 0)
        except (TypeError, ValueError):
            task_age_minutes = 0.0
        request_data: dict = {}
        if isinstance(raw_request, str):
            try:
                request_data = json.loads(raw_request)
            except (TypeError, json.JSONDecodeError):
                request_data = {}
        elif isinstance(raw_request, dict):
            request_data = raw_request

        external_task_id = task.get("task_id") or ""
        service_name = model or request_data.get("img_service") or request_data.get("service_name") or ""

        # A durable provider success cannot become a failed/refunded generation
        # because Telegram or the provider's later status lookup is unavailable.
        provider_status = "completed" if task.get("result_url") else None
        if provider_status is None and external_task_id and service_name:
            provider_status = await check_task_with_provider(external_task_id, service_name)

        if provider_status == "completed":
            if on_completed is not None:
                try:
                    if await on_completed(task):
                        logger.warning(
                            "Watchdog: replayed completed upstream task %s (provider_task_id=%s, model=%s)",
                            tid,
                            external_task_id,
                            model,
                        )
                        recovered += 1
                except Exception:
                    logger.exception(
                        "Watchdog: completed-task replay failed for task %s provider_task_id=%s",
                        tid,
                        external_task_id,
                    )
            continue

        if provider_status == "failed":
            if await force_fail_task(tid, uid, cost, expected_provider_task_id=external_task_id,
                                     provider_confirmed_failed=True):
                logger.warning(
                    "Watchdog: recovered failed upstream task %s (user=%s, model=%s, cost=%s)",
                    tid, uid, model, cost,
                )
                recovered += 1
                await _notify_failed_recovery(on_failed, task, tid)
            continue

        # Задачи старше MAX_STUCK_MINUTES — принудительно в failed.
        # Возраст вычислен часами самой БД в get_stuck_tasks(), без timezone drift.
        if task_age_minutes >= MAX_STUCK_MINUTES:
            if await force_fail_task(tid, uid, cost):
                logger.warning(
                    "Watchdog: force-failed task %s (user=%s, model=%s, cost=%s) "
                    "— stuck for >%s min (provider_status=%s)",
                    tid, uid, model, cost, MAX_STUCK_MINUTES, provider_status or "unknown",
                )
                recovered += 1
                await _notify_failed_recovery(on_failed, task, tid)
            continue

    if recovered:
        logger.info(
            "Watchdog cycle: %d/%d stuck tasks recovered",
            recovered, len(stuck),
        )
    return recovered


async def watchdog_loop(on_completed=None, on_failed=None):
    """Бесконечный цикл watchdog, запускается при старте бота."""
    # Задержка при старте — даём БД инициализироваться
    await asyncio.sleep(15)
    logger.info(
        "Task watchdog started: interval=%ss, threshold=%smin, max_stuck=%smin",
        WATCHDOG_INTERVAL_SECONDS, STUCK_THRESHOLD_MINUTES, MAX_STUCK_MINUTES,
    )
    while True:
        try:
            await run_watchdog_cycle(
                on_completed=on_completed,
                on_failed=on_failed,
            )
        except Exception:
            logger.exception("Watchdog cycle error")
        await asyncio.sleep(WATCHDOG_INTERVAL_SECONDS)
