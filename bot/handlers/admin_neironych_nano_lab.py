"""Private Nano Banana test lab, independent of public generation and billing."""

from __future__ import annotations

import asyncio
import html
import json
import logging
import uuid
from typing import Any

from aiogram import F, Router, types
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.config import config
from bot.database import get_bot_setting, set_bot_setting
from bot.handlers.generation import _save_reference_image_from_message
from bot.services.neironych_nano_banana_admin_service import (
    NanoLabError,
)
from bot.services.neironych_nano_banana_admin_service import (
    neironych_nano_banana_admin_service as service,
)

router = Router(name="admin_neironych_nano_lab")
logger = logging.getLogger(__name__)
LABELS = {"nano-banana-2.1": "Nano Banana 2.1", "nano-banana-pro": "Nano Banana Pro"}
_LOCKS: dict[int, asyncio.Lock] = {}
_ACTIVE: dict[int, asyncio.Task] = {}
MAX_FILE_BYTES = 20 * 1024 * 1024


class NanoLabStates(StatesGroup):
    prompt = State()
    references = State()


def _lock(admin_id: int) -> asyncio.Lock:
    return _LOCKS.setdefault(admin_id, asyncio.Lock())


def _private_admin(user, chat) -> bool:
    return bool(user and chat and chat.type == "private" and config.is_admin(user.id))


def _nonce() -> str:
    return uuid.uuid4().hex[:16]


async def _load(admin_id: int) -> dict[str, Any]:
    raw = await get_bot_setting(f"neironych_nano_lab:{admin_id}")
    if raw:
        return json.loads(raw)
    return {
        "model": service.MODELS[0], "prompt": "", "references": [],
        "ratio": "1:1", "resolution": "1K", "nonce": _nonce(), "job": {},
    }


async def _save(admin_id: int, data: dict[str, Any]) -> None:
    if not await set_bot_setting(
        f"neironych_nano_lab:{admin_id}", json.dumps(data), updated_by_telegram_id=admin_id
    ):
        raise RuntimeError("Unable to persist Neironych image lab session")


def _keyboard(rows):
    builder = InlineKeyboardBuilder()
    for row in rows:
        builder.row(*[
            types.InlineKeyboardButton(text=label, callback_data=f"admin_nano:{action}")
            for label, action in row
        ])
    return builder.as_markup()


def _back():
    return _keyboard([[("⬅️ Настройки", "open")]])


def _blocked(job: dict) -> bool:
    return job.get("status") in {"running", "unknown", "ready"}


def _dashboard(data: dict, active: bool):
    job = data["job"]
    model = data["model"]
    status = {
        "running": "⏳ отправлен / выполняется",
        "unknown": "⚠️ необходимо восстановление",
        "ready": "✅ готов, доставка не подтверждена",
        "delivered": "✅ доставлен",
        "failed": "❌ завершён без доступного результата",
    }.get(job.get("status"), "нет задачи")
    text = (
        f"🧪 <b>{LABELS[model]} · Нейроныч</b>\n\n"
        f"Режим: {'Фото → фото' if data['references'] else 'Текст → фото'}\n"
        f"Формат: <b>{data['ratio']}</b> · <b>{data['resolution']}</b>\n"
        f"Референсы: {len(data['references'])}/{service.MAX_REFERENCES}\n"
        f"Промпт: <i>{html.escape(data['prompt'][:600] or 'не задан')}</i>\n\n"
        f"Последний запрос: {status}\n"
        "Бананы не списываются. Генерация расходует баланс аккаунта Нейроныча."
    )
    if job.get("id"):
        last_model = LABELS.get(job.get("body", {}).get("model"), "—")
        text += f"\nМодель задачи: {last_model}\nID: <code>{html.escape(job['id'])}</code>"
    if job.get("provider_id"):
        text += f"\nID Нейроныча: <code>{html.escape(job['provider_id'])}</code>"
    if job.get("error"):
        text += f"\n{html.escape(job['error'])}"
    if not service.enabled:
        text += "\n⚠️ Ключ Нейроныча не настроен."
    rows = [
        [(("✅ " if model == key else "") + label, f"model:{key}")]
        for key, label in LABELS.items()
    ]
    rows += [
        [("✍️ Промпт", "prompt"), ("🖼 Референсы", "refs")],
        [("↔️ Формат", "ratios"), ("✨ Разрешение", "resolutions")],
    ]
    if not active and not _blocked(job):
        rows.append([("🚀 Создать", f"generate:{data['nonce']}")])
    if job.get("id"):
        rows.append([("🔄 Статус", "status")])
        if not active and job.get("status") in {"running", "unknown", "ready", "delivered"}:
            rows.append([("📥 Получить / восстановить", "recover")])
    rows.append([("ℹ️ Возможности", "info")])
    markup = _keyboard(rows)
    markup.inline_keyboard.append([
        types.InlineKeyboardButton(text="⬅️ В тесты", callback_data="admin_test_lab"),
        types.InlineKeyboardButton(text="🏠 Главное меню", callback_data="back_main"),
    ])
    return text, markup


async def _show(message, data, admin_id, *, edit=True):
    text, markup = _dashboard(data, admin_id in _ACTIVE)
    if edit:
        try:
            await message.edit_text(text, reply_markup=markup, parse_mode="HTML")
            return
        except TelegramAPIError:
            pass
    await message.answer(text, reply_markup=markup, parse_mode="HTML")


async def _notify(bot, admin_id, text):
    if config.is_admin(admin_id):
        try:
            await bot.send_message(admin_id, text, reply_markup=_back())
        except TelegramAPIError:
            logger.warning("neironych_nano notification_failed admin_id=%s", admin_id)


async def _update_job(admin_id, job):
    async with _lock(admin_id):
        data = await _load(admin_id)
        if data["job"].get("id") != job["id"]:
            raise RuntimeError("Nano lab job was replaced")
        data["job"] = job
        await _save(admin_id, data)


async def _run(bot, admin_id: int, job: dict, *, recovery: bool):
    request_id = job["id"]
    model = job["body"]["model"]
    logger.info(
        "neironych_nano start admin_id=%s client_request_id=%s model=%s recovery=%s",
        admin_id, request_id, model, recovery,
    )
    if not config.is_admin(admin_id):
        return
    try:
        if recovery and job.get("telegram_file_id"):
            await bot.send_document(admin_id, job["telegram_file_id"], caption=f"✅ {LABELS[model]} · Нейроныч\nID: {request_id}", reply_markup=_back())
            return
        result = await service.generate(job["path"], job["body"], request_id, recovery=recovery)
    except NanoLabError as exc:
        # A failed recovery may be an auth/transport problem, not the outcome of the original paid call.
        if job.get("status") not in {"ready", "delivered"}:
            job["status"] = "failed" if exc.definitive and not recovery else "unknown"
        job["error"] = str(exc)
        if recovery and exc.status == 410 and job.get("status") != "delivered":
            # Replay retention can expire. Only a confirmed terminal state may unlock a new request.
            try:
                record = await service.status(request_id)
            except NanoLabError:
                pass
            else:
                if record.get("status") in {"completed", "failed", "cancelled", "canceled", "expired"}:
                    job.update(status="failed", error="Срок хранения результата у Нейроныча истёк; можно создать новую задачу.")
        await _update_job(admin_id, job)
        logger.warning(
            "neironych_nano provider_error admin_id=%s client_request_id=%s model=%s http=%s status=%s",
            admin_id, request_id, model, exc.status, job["status"],
        )
        await _notify(bot, admin_id, f"{job['error']}\nID: {request_id}")
        return
    except TelegramAPIError:
        await _notify(bot, admin_id, "Не удалось повторно отправить оригинал. Попробуйте позже.")
        return
    job.update(status="ready", provider_id=result.request_id, error="")
    await _update_job(admin_id, job)
    if not config.is_admin(admin_id):
        return
    try:
        sent = await bot.send_document(
            admin_id, BufferedInputFile(result.data, filename=f"{model}.{result.extension}"),
            caption=f"✅ {LABELS[model]} · Нейроныч\nОригинал · {job['body']['resolution'].upper()}\nID: {result.request_id or request_id}",
            reply_markup=_back(),
        )
    except TelegramAPIError:
        logger.warning("neironych_nano delivery_failed admin_id=%s client_request_id=%s", admin_id, request_id)
        await _notify(bot, admin_id, "Изображение готово, но Telegram не принял файл. Нажмите «Получить / восстановить».")
        return
    job.update(status="delivered", telegram_file_id=sent.document.file_id, error="")
    await _update_job(admin_id, job)
    logger.info(
        "neironych_nano delivered admin_id=%s client_request_id=%s provider_id=%s model=%s",
        admin_id, request_id, result.request_id, model,
    )


async def _status(bot, admin_id, job):
    try:
        record = await service.status(job["id"])
    except NanoLabError as exc:
        await _notify(bot, admin_id, f"{exc}\nID: {job['id']}\nНе создавайте новый ключ при неизвестном исходе.")
        return
    status = str(record.get("status", "unknown"))
    # Only a provider-confirmed terminal failure can release an ambiguous job.
    if status in {"failed", "cancelled", "canceled", "expired"} and job.get("status") not in {"ready", "delivered"}:
        job.update(status="failed", error="")
        await _update_job(admin_id, job)
    charge = record.get("actual_charge_rub")
    charge_text = f"\nФактическое списание: {charge} ₽" if charge is not None else ""
    await _notify(bot, admin_id, f"Нейроныч: {status}\nID: {job['id']}{charge_text}")
    logger.info("neironych_nano status admin_id=%s client_request_id=%s status=%s", admin_id, job["id"], status)


def _start(admin_id, coroutine):
    task = asyncio.create_task(coroutine)
    _ACTIVE[admin_id] = task

    def done(completed):
        if _ACTIVE.get(admin_id) is completed:
            _ACTIVE.pop(admin_id, None)
        if not completed.cancelled() and completed.exception():
            logger.error("neironych_nano background_failed admin_id=%s error_type=%s", admin_id, type(completed.exception()).__name__)

    task.add_done_callback(done)


def _prepare_job(data: dict, nonce: str) -> dict:
    if nonce != data["nonce"] or _blocked(data["job"]):
        raise ValueError("Кнопка устарела или предыдущая задача ещё не завершена.")
    path, body = service.build_payload(
        model=data["model"], prompt=data["prompt"], ratio=data["ratio"],
        resolution=data["resolution"], references=data["references"],
    )
    job = {"id": str(uuid.uuid4()), "path": path, "body": body, "status": "running"}
    data.update(job=job, nonce=_nonce())
    return job


@router.callback_query(F.data.startswith("admin_nano:"))
async def handle_callback(callback: types.CallbackQuery, state: FSMContext):
    if not callback.message or not _private_admin(callback.from_user, callback.message.chat):
        await callback.answer("⛔ Только для админов в личном чате.", show_alert=True)
        return
    await callback.answer()
    admin_id = callback.from_user.id
    parts = callback.data.split(":", 2)
    action, value = parts[1], parts[2] if len(parts) > 2 else ""
    async with _lock(admin_id):
        data = await _load(admin_id)
        job = data["job"]
        try:
            if action == "open":
                await state.set_state(None)
            elif action == "model" and value in LABELS:
                data["model"] = value
                data["nonce"] = _nonce()
                if data["ratio"] not in service.ratios(value):
                    data["ratio"] = "1:1"
            elif action in {"prompt", "prompt_clear"}:
                if action == "prompt_clear":
                    data["prompt"] = ""
                    data["nonce"] = _nonce()
                    await _save(admin_id, data)
                await state.set_state(NanoLabStates.prompt)
                await callback.message.answer(
                    "Отправьте промпт. Следующее сообщение заменит предыдущий текст.",
                    reply_markup=_keyboard([[("✅ Готово", "open"), ("🗑 Очистить", "prompt_clear")]]),
                )
                return
            elif action in {"refs", "refs_clear", "refs_pop"}:
                if action == "refs_clear":
                    data["references"] = []
                elif action == "refs_pop":
                    data["references"] = data["references"][:-1]
                data["nonce"] = _nonce()
                await _save(admin_id, data)
                await state.set_state(NanoLabStates.references)
                await callback.message.answer(
                    f"Отправьте JPEG, PNG или WEBP (до 20 МБ). Референсов: {len(data['references'])}/{service.MAX_REFERENCES}.",
                    reply_markup=_keyboard([[("✅ Готово", "open")], [("↩️ Удалить последний", "refs_pop"), ("🗑 Очистить", "refs_clear")]]),
                )
                return
            elif action in {"ratios", "resolutions"}:
                field = "ratio" if action == "ratios" else "resolution"
                options = service.ratios(data["model"]) if field == "ratio" else service.RESOLUTIONS
                rows = [[(v, f"{field}:{v}") for v in options[i:i+3]] for i in range(0, len(options), 3)]
                await callback.message.answer("Выберите параметр:", reply_markup=_keyboard(rows + [[("⬅️ Назад", "open")]]))
                return
            elif action == "ratio" and value in service.ratios(data["model"]):
                data["ratio"] = value
                data["nonce"] = _nonce()
            elif action == "resolution" and value in service.RESOLUTIONS:
                data["resolution"] = value
                data["nonce"] = _nonce()
            elif action == "info":
                await callback.message.answer(
                    "Nano Banana 2.1 и Pro: 1K/2K/4K, до 14 фото. Один результат за запуск. "
                    "2.1 дополнительно поддерживает 1:4, 4:1, 1:8, 8:1. Только Нейроныч, без fallback. "
                    "Восстановление повторяет исходный ключ, а не создаёт новую платную задачу. "
                    "После доставки оригинал можно повторно получить из Telegram.",
                    reply_markup=_back(),
                )
                return
            elif action == "generate":
                if admin_id in _ACTIVE:
                    raise ValueError("Предыдущая операция ещё выполняется.")
                if not service.enabled:
                    raise ValueError("Ключ Нейроныча не настроен.")
                job = _prepare_job(data, value)
                await state.set_state(None)
                await _save(admin_id, data)  # Durable before any paid POST.
                _start(admin_id, _run(callback.bot, admin_id, job, recovery=False))
                await _show(callback.message, data, admin_id)
                return
            elif action in {"status", "recover"}:
                if admin_id in _ACTIVE:
                    raise ValueError("Операция уже выполняется. Дождитесь ответа.")
                if not job.get("id"):
                    raise ValueError("Нет задачи.")
                if action == "recover" and job.get("status") not in {"running", "unknown", "ready", "delivered"}:
                    raise ValueError("Эта задача завершилась без доступного результата.")
                await state.set_state(None)
                _start(admin_id, _status(callback.bot, admin_id, job) if action == "status" else _run(callback.bot, admin_id, job, recovery=True))
                await _show(callback.message, data, admin_id)
                return
            else:
                raise ValueError("Кнопка устарела. Откройте тест заново.")
            await _save(admin_id, data)
            await state.set_state(None)
            await _show(callback.message, data, admin_id)
        except (ValueError, TypeError) as exc:
            await callback.message.answer(str(exc), reply_markup=_back())
        except (RuntimeError, TelegramAPIError):
            logger.warning("neironych_nano action_failed admin_id=%s action=%s", admin_id, action)
            await callback.message.answer("Не удалось выполнить действие. Проверьте статус перед повтором.", reply_markup=_back())


@router.message(NanoLabStates.prompt)
@router.message(NanoLabStates.references)
async def receive_message(message: types.Message, state: FSMContext):
    if not _private_admin(message.from_user, message.chat):
        await state.clear()
        return
    admin_id = message.from_user.id
    async with _lock(admin_id):
        data = await _load(admin_id)
        if await state.get_state() == NanoLabStates.prompt.state:
            prompt = (message.text or "").strip()
            if not prompt or prompt.startswith("/") or len(prompt) > service.MAX_PROMPT:
                await message.answer("Отправьте текст до 20 000 символов.", reply_markup=_back())
                return
            data["prompt"] = prompt
        else:
            if len(data["references"]) >= service.MAX_REFERENCES:
                await message.answer("Достигнут лимит 14 фото.", reply_markup=_back())
                return
            media = message.photo[-1] if message.photo else message.document
            if media and media.file_size and media.file_size > MAX_FILE_BYTES:
                await message.answer("Файл больше 20 МБ.", reply_markup=_back())
                return
            url, error = await _save_reference_image_from_message(message, original_filename_prefix="neironych-nano-lab")
            if error or not url:
                await message.answer(error or "Не удалось сохранить референс.", reply_markup=_back())
                return
            if url not in data["references"]:
                data["references"].append(url)
        # Invalidate any previous launch button after draft changes.
        data["nonce"] = _nonce()
        await _save(admin_id, data)
        await message.answer(f"✅ Сохранено. Референсов: {len(data['references'])}/{service.MAX_REFERENCES}.", reply_markup=_back())
