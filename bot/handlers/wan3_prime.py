"""Telegram FSM for Wan 3.0 Video Prime.

The handler owns conversational state, ordered media slots and option editing.
Lifecycle, billing, owned media storage, import validation and delivery are
delegated to the lazy `bot.wan3_prime_api` facade.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import uuid
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from functools import wraps
from typing import Any

from aiogram import F, Router, types
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

from bot.repeat_personalization import validate_repeat_scalar_value
from bot.services.happywan_contract import HAPPYWAN_MAX_PROMPT_LENGTH, HAPPYWAN_SECONDS
from bot.services.prompt_fragment_coalescer import (
    PROMPT_FRAGMENT_LONG_QUIET_SECONDS,
    PROMPT_FRAGMENT_LONG_THRESHOLD,
)
from bot.services.telegram_draft_prompt_fragments import (
    TelegramDraftPromptFragments,
    prompt_message_identity,
)
from bot.services.wan3_prime_lifecycle import Wan3PrimeLifecycleError
from bot.services.wan3_prime_media import Wan3PrimeValidationError
from bot.services.wan3_prime_service import Wan3PrimeService

logger = logging.getLogger(__name__)
router = Router(name="wan3_prime")

TELEGRAM_DIRECT_DOWNLOAD_BYTES = 20 * 1024 * 1024
MAX_IMAGE_REFS = 10
MAX_VIDEO_REFS = 5
MAX_AUDIO_REFS = 5
MAX_FILE_REFS = 1
MAX_LINK_REFS = 1

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
VIDEO_EXTS = {".mp4", ".mov"}
AUDIO_EXTS = {".wav", ".mp3", ".oga", ".ogg", ".m4a"}
FILE_EXTS = {".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt", ".pdf", ".txt", ".key", ".pages", ".numbers", ".md"}

WAN3_MODE_LABELS = {
    "text": "Текст",
    "first_frame": "Первый кадр",
    "first_last": "Первый + последний кадр",
    "reference": "Референсы",
    "edit": "Правка видео",
    "file": "Файл",
    "link": "Ссылка",
}
RESOLUTIONS = ("480P", "720P", "1080P")
RATIOS = ("adaptive", "16:9", "4:3", "1:1", "3:4", "9:16")
DURATIONS = (-1,) + tuple(range(2, 31))

_ACTOR_LOCKS: dict[int, asyncio.Lock] = {}
_HAPPY_PROMPT_FRAGMENTS = TelegramDraftPromptFragments(
    limit=HAPPYWAN_MAX_PROMPT_LENGTH, quiet=PROMPT_FRAGMENT_LONG_QUIET_SECONDS,
)


class Wan3PrimeStates(StatesGroup):
    dashboard = State()
    settings = State()
    choosing_mode = State()
    waiting_prompt = State()
    waiting_repeat_input = State()
    waiting_first_frame = State()
    waiting_last_frame = State()
    waiting_source_video = State()
    waiting_image_reference = State()
    waiting_video_reference = State()
    waiting_audio_reference = State()
    waiting_file_reference = State()
    waiting_link_reference = State()
    waiting_seed = State()
    waiting_duration = State()
    reviewing = State()


@dataclass
class Wan3PrimeDraft:
    scenario: str = "text"
    auto_mode: bool = True
    media_message_order: dict[str, int] = field(default_factory=dict)
    prompt: str = ""
    first_frame_url: str | None = None
    last_frame_url: str | None = None
    reference_image_urls: list[str] = field(default_factory=list)
    reference_video_urls: list[str] = field(default_factory=list)
    reference_audio_urls: list[str] = field(default_factory=list)
    reference_file_urls: list[str] = field(default_factory=list)
    reference_link_urls: list[str] = field(default_factory=list)
    resolution: str = "1080P"
    aspect_ratio: str = "adaptive"
    duration: int = 5
    audio: bool = True
    seed: int | None = None
    nsfw_checker: bool = False
    client_request_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    idempotency_key: str = field(default_factory=lambda: str(uuid.uuid4()))
    quote_hash: str | None = None
    mode_drafts: dict[str, dict[str, Any]] = field(default_factory=dict)
    last_quote: dict[str, Any] | None = None
    source_feed_gen_id: int | None = None
    trend_id: int | None = None
    repeat_plan_hash: str | None = None
    repeat_replacements: dict[str, str] = field(default_factory=dict)
    repeat_slots: list[dict[str, Any]] = field(default_factory=list)
    # Historical FSM key: holds the public repeat fields, including scalars.
    repeat_photo_fields: list[dict[str, Any]] = field(default_factory=list)
    repeat_user_values: dict[str, str] = field(default_factory=dict)
    model: str = "wan_3_prime"
    happywan_result_repeat: bool = False
    happywan_review_token: str | None = None
    happywan_repeat_offer: dict[str, Any] | None = None
    happywan_repeat_revision: str | None = None
    happywan_repeat_submission: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        # Explicit frame/edit recipes predate auto_mode. Their intent must remain
        # pinned even when a constructor or stored recipe omits the new flag.
        if self.scenario in {"first_frame", "first_last", "edit"}:
            self.auto_mode = False


def _new_ids(draft: Wan3PrimeDraft) -> None:
    draft.client_request_id = str(uuid.uuid4())
    draft.idempotency_key = str(uuid.uuid4())
    draft.quote_hash = None
    draft.last_quote = None


def invalidate_quote(draft: Wan3PrimeDraft) -> None:
    draft.quote_hash = None
    draft.last_quote = None
    draft.happywan_review_token = None


def draft_from_state(data: dict[str, Any] | None) -> Wan3PrimeDraft:
    source = dict(data or {}).get("wan3_prime") if isinstance(data, dict) else None
    if not isinstance(source, dict):
        return Wan3PrimeDraft()
    allowed = set(Wan3PrimeDraft.__dataclass_fields__)  # type: ignore[attr-defined]
    payload = {key: deepcopy(value) for key, value in source.items() if key in allowed}
    draft = Wan3PrimeDraft()
    for key, value in payload.items():
        setattr(draft, key, value)
    if "auto_mode" not in payload:
        draft.auto_mode = draft.scenario not in {"first_frame", "first_last", "edit"}
    if not draft.client_request_id:
        draft.client_request_id = str(uuid.uuid4())
    if not draft.idempotency_key:
        draft.idempotency_key = str(uuid.uuid4())
    return draft


def draft_to_state(draft: Wan3PrimeDraft) -> dict[str, Any]:
    return {"wan3_prime": asdict(draft)}


def _snapshot_mode(draft: Wan3PrimeDraft) -> dict[str, Any]:
    data = asdict(draft)
    data.pop("mode_drafts", None)
    return data


def _restore_mode(base: Wan3PrimeDraft, scenario: str) -> Wan3PrimeDraft | None:
    saved = base.mode_drafts.get(scenario)
    if not isinstance(saved, dict):
        return None
    restored = Wan3PrimeDraft(**{key: deepcopy(value) for key, value in saved.items() if key in Wan3PrimeDraft.__dataclass_fields__})  # type: ignore[attr-defined]
    restored.mode_drafts = deepcopy(base.mode_drafts)
    restored.client_request_id = base.client_request_id
    restored.idempotency_key = base.idempotency_key
    restored.quote_hash = None
    restored.last_quote = None
    return restored


def apply_wan3_mode(draft: Wan3PrimeDraft, scenario: str) -> Wan3PrimeDraft:
    if draft.source_feed_gen_id or draft.trend_id:
        raise ValueError("Режим повтора сохранён из публикации. Для другого режима создайте новую задачу.")
    if scenario == "auto":
        draft.mode_drafts[draft.scenario] = _snapshot_mode(draft)
        # Explicit frame roles use a separate draft. Returning to automatic input
        # restores the saved references before adding any explicitly chosen frames.
        if draft.scenario in {"first_frame", "first_last"}:
            saved = next((draft.mode_drafts.get(key) for key in ("reference", "file", "link", "text")
                          if draft.mode_drafts.get(key)), {})
            for name in ("reference_image_urls", "reference_video_urls", "reference_audio_urls", "reference_file_urls", "reference_link_urls"):
                if not getattr(draft, name):
                    setattr(draft, name, list(saved.get(name) or []))
        for url in (draft.first_frame_url, draft.last_frame_url):
            if url and url not in draft.reference_image_urls:
                draft.reference_image_urls = append_ordered_slot(draft.reference_image_urls, url, limit=MAX_IMAGE_REFS, label="Image")
        draft.first_frame_url = None
        draft.last_frame_url = None
        draft.auto_mode = True
        sync_auto_scenario(draft)
        invalidate_quote(draft)
        return draft
    draft.auto_mode = False
    if scenario not in Wan3PrimeService.SCENARIOS:
        raise ValueError("Неизвестный режим Wan 3.0")
    draft.mode_drafts[draft.scenario] = _snapshot_mode(draft)
    restored = _restore_mode(draft, scenario)
    if restored:
        restored.auto_mode = False
        return restored
    next_draft = Wan3PrimeDraft(**{key: deepcopy(getattr(draft, key)) for key in Wan3PrimeDraft.__dataclass_fields__ if key != "mode_drafts"})  # type: ignore[attr-defined]
    next_draft.mode_drafts = deepcopy(draft.mode_drafts)
    next_draft.scenario = scenario
    invalidate_quote(next_draft)
    if scenario in {"text", "first_frame", "first_last"}:
        next_draft.reference_image_urls = []
        next_draft.reference_video_urls = []
        next_draft.reference_audio_urls = []
        next_draft.reference_file_urls = []
        next_draft.reference_link_urls = []
    if scenario not in {"first_frame", "first_last"}:
        next_draft.first_frame_url = None
        next_draft.last_frame_url = None
    if scenario != "first_last":
        next_draft.last_frame_url = None
    return next_draft


def sync_auto_scenario(draft: Wan3PrimeDraft) -> None:
    """Presence selects a reference scenario; editing/frame roles need consent."""
    if not draft.auto_mode or draft.source_feed_gen_id or draft.trend_id:
        return
    if draft.reference_image_urls or draft.reference_video_urls or draft.reference_audio_urls:
        draft.scenario = "reference"
    elif draft.reference_file_urls:
        draft.scenario = "file"
    elif draft.reference_link_urls:
        draft.scenario = "link"
    else:
        draft.scenario = "text"


def append_ordered_slot(values: list[str], url: str, *, limit: int, label: str) -> list[str]:
    cleaned = str(url or "").strip()
    if not cleaned:
        raise ValueError(f"Пустой слот {label}")
    if len(values) >= limit:
        raise ValueError(f"Wan 3.0 принимает максимум {limit}: {label}")
    return [*values, cleaned]


def remove_ordered_slot(values: list[str], index: int, *, label: str) -> list[str]:
    if index < 0 or index >= len(values):
        raise ValueError(f"Нет слота {label}{index + 1}")
    return [value for pos, value in enumerate(values) if pos != index]


def build_wan3_payload(draft: Wan3PrimeDraft) -> dict[str, Any]:
    sync_auto_scenario(draft)
    return {
        "model": draft.model,
        **({**({"trend_id": draft.trend_id} if draft.trend_id else {"source_feed_gen_id": draft.source_feed_gen_id}),
            "repeat_plan_hash": draft.repeat_plan_hash, "repeat_replacements": dict(draft.repeat_replacements),
            **({"repeat_user_values": dict(draft.repeat_user_values)} if draft.repeat_photo_fields else {})}
           if draft.source_feed_gen_id or draft.trend_id else {}),
        "scenario": draft.scenario,
        "prompt": draft.prompt,
        "resolution": draft.resolution,
        "aspect_ratio": draft.aspect_ratio,
        "duration": draft.duration,
        "audio": draft.audio,
        **({} if draft.happywan_result_repeat else {"seed": draft.seed, "nsfw_checker": draft.nsfw_checker}),
        "first_frame_url": draft.first_frame_url,
        "last_frame_url": draft.last_frame_url,
        "reference_image_urls": list(draft.reference_image_urls),
        "reference_video_urls": list(draft.reference_video_urls),
        "reference_audio_urls": list(draft.reference_audio_urls),
        "reference_file_urls": list(draft.reference_file_urls),
        "reference_link_urls": list(draft.reference_link_urls),
    }


def validate_wan3_draft(draft: Wan3PrimeDraft) -> None:
    sync_auto_scenario(draft)
    if draft.source_feed_gen_id or draft.trend_id:
        required = {slot["key"] for slot in draft.repeat_slots if slot["binding"] == "upload"}
        if not draft.repeat_plan_hash or set(draft.repeat_replacements) != required or any(not value for value in draft.repeat_replacements.values()):
            raise ValueError("Загрузите свои материалы для каждого заменяемого места")
        if any(field.get("image_choices") and not draft.repeat_user_values.get(field["key"])
               for field in draft.repeat_photo_fields):
            raise ValueError("Выберите фото для каждого варианта повтора")
        for parameter in draft.repeat_photo_fields:
            if not parameter.get("image_choices"):
                validate_repeat_scalar_value(parameter, draft.repeat_user_values.get(parameter["key"]))
        if draft.duration not in _wan3_durations(draft) or (draft.seed is not None and not 0 <= int(draft.seed) <= Wan3PrimeService.MAX_SEED):
            raise ValueError("Проверьте длительность и Seed")
        return
    if draft.scenario == "edit" and (not draft.reference_video_urls or not draft.reference_video_urls[0]):
        raise ValueError("Добавьте исходное видео Video1 перед расчётом")
    Wan3PrimeService._validate_scenario(
        scenario=draft.scenario,
        first_frame_url=draft.first_frame_url,
        last_frame_url=draft.last_frame_url,
        reference_image_urls=draft.reference_image_urls,
        reference_video_urls=draft.reference_video_urls,
        reference_audio_urls=draft.reference_audio_urls,
        reference_file_urls=draft.reference_file_urls,
        reference_link_urls=draft.reference_link_urls,
    )
    prompt = str(draft.prompt or "").strip()
    if draft.scenario == "text" and not prompt:
        raise ValueError("Введите промпт")
    if draft.scenario == "edit" and not prompt:
        raise ValueError("Введите инструкции правки")
    if draft.duration not in DURATIONS:
        raise ValueError("Длительность Wan 3.0: Auto или 2-30 секунд")
    if draft.seed is not None and not 0 <= int(draft.seed) <= Wan3PrimeService.MAX_SEED:
        raise ValueError("Seed Wan 3.0 должен быть 0-2147483647")


async def _runtime():
    from bot import wan3_prime_api

    return wan3_prime_api


def _actor_lock(actor_id: int) -> asyncio.Lock:
    lock = _ACTOR_LOCKS.get(actor_id)
    if lock is None:
        lock = asyncio.Lock()
        _ACTOR_LOCKS[actor_id] = lock
    return lock


def _draft_identity(data: dict[str, Any]) -> tuple[Any, Any]:
    return (dict(data.get("wan3_prime") or {}).get("client_request_id"), data.get("wan3_reset_token"))



def _wan_editor_model(data: dict[str, Any]) -> bool:
    model = data.get("v_model", "wan_3_prime")
    if model in {"wan_3_prime", "wan_3"}:
        return True
    payload = data.get("wan3_prime") or {}
    return (model in {"happywan", "happywan_prime"} and payload.get("model") == model
            and payload.get("happywan_result_repeat") is True
            and bool(payload.get("source_feed_gen_id") or payload.get("trend_id")))

def _serialized_draft_edit(handler):
    @wraps(handler)
    async def wrapped(event, state):
        entry_data = await state.get_data()
        identity = _draft_identity(entry_data)
        entered_wan = await _wan_media_flow_active(state, entry_data)
        async with _actor_lock(event.from_user.id):
            current_data = await state.get_data()
            left_flow = entered_wan and not await _wan_media_flow_active(state, current_data)
            other_model = handler.__name__ != "open_wan3_prime" and not _wan_editor_model(current_data)
            frozen_repeat = bool((current_data.get("wan3_prime") or {}).get("happywan_repeat_submission"))
            if frozen_repeat and handler.__name__ not in {"submit_happywan_repeat_callback", "open_wan3_prime"}:
                await event.answer("Этот запрос уже отправлен. Создайте новую задачу.")
                return
            if _draft_identity(current_data) != identity or left_flow or other_model:
                await event.answer("Задача изменилась. Повторите действие для новой задачи.")
                return
            return await handler(event, state)
    return wrapped


def _keyboard(rows: list[list[tuple[str, str]]]) -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup(
        inline_keyboard=[
            [types.InlineKeyboardButton(text=text, callback_data=data) for text, data in row]
            for row in rows
        ]
    )


def _mode_keyboard() -> types.InlineKeyboardMarkup:
    return _keyboard([
        [("Автоматически по материалам", "wan3_mode:auto")],
        [("Первый кадр", "wan3_mode:first_frame"), ("Первый + последний", "wan3_mode:first_last")],
        [("Править исходное видео Video1", "wan3_mode:edit")],
        [("Назад к задаче", "wan3_dashboard")],
    ])


def settings_keyboard(draft: Wan3PrimeDraft) -> types.InlineKeyboardMarkup:
    rows: list[list[tuple[str, str]]] = [
        [("Роли материалов", "wan3_modes"), ("Новая задача", "wan3_new")],
        [("Промпт/инструкции", "wan3_prompt")],
    ]
    if not (draft.source_feed_gen_id or draft.trend_id) and draft.scenario in {"first_frame", "first_last"}:
        rows.append([("Первый кадр", "wan3_media:first"), ("Последний кадр", "wan3_media:last")])
    if not (draft.source_feed_gen_id or draft.trend_id) and draft.scenario == "edit":
        rows.append([("Video1 источник", "wan3_media:source_video"), ("Видео 2-5", "wan3_media:video")])
    if not (draft.source_feed_gen_id or draft.trend_id) and draft.scenario in {"reference", "edit", "file", "link"}:
        rows.append([("Image 1-10", "wan3_media:image"), ("Video refs", "wan3_media:video"), ("Audio 1-5", "wan3_media:audio")])
        rows.append([("Файл 1", "wan3_media:file"), ("Webpage 1", "wan3_media:link")])
    if draft.source_feed_gen_id or draft.trend_id:
        rows[0] = [("Новая задача", "wan3_new")]
        for slot in draft.repeat_slots:
            if slot["binding"] == "upload":
                label = _repeat_slot_label(slot)
                prefix = "✅ " if draft.repeat_replacements.get(slot["key"]) else "➕ "
                rows.append([(prefix + label, "wan3_repeat_slot:" + slot["key"])])
    rows.extend(_repeat_photo_buttons(draft))
    rows.append([("480P", "wan3_set:resolution:480P"), ("720P", "wan3_set:resolution:720P"),
                 ("1080P", "wan3_set:resolution:1080P")])
    if not draft.happywan_result_repeat or draft.scenario not in {"edit", "extend"}:
        rows.extend([
            [("adaptive", "wan3_set:ratio:adaptive"), ("16:9", "wan3_set:ratio:16:9"), ("9:16", "wan3_set:ratio:9:16")],
            [("4:3", "wan3_set:ratio:4:3"), ("1:1", "wan3_set:ratio:1:1"), ("3:4", "wan3_set:ratio:3:4")],
        ])
        if draft.happywan_result_repeat:
            rows.append([("21:9", "wan3_set:ratio:21:9")])
    if not draft.happywan_result_repeat or draft.scenario != "edit":
        rows.append([("Длительность · " + ("Auto" if draft.duration == -1 else f"{draft.duration} с"), "wan3_duration")])
    if draft.happywan_result_repeat:
        rows.append([("Аудио вкл/выкл", "wan3_toggle:audio")])
    else:
        rows.extend([
            [("Seed", "wan3_seed"), ("Seed Auto", "wan3_set:seed:auto")],
            [("Аудио вкл/выкл", "wan3_toggle:audio"), ("NSFW check", "wan3_toggle:nsfw")],
        ])
    if not draft.happywan_result_repeat:
        rows.append([("Проверить стоимость", "wan3_quote")])
    rows.append([("Готово · к задаче", "wan3_dashboard")])
    return _keyboard(rows)


def _wan3_durations(draft: Wan3PrimeDraft) -> tuple[int, ...]:
    return (-1, *HAPPYWAN_SECONDS) if draft.happywan_result_repeat else DURATIONS


def _wan3_draft_label(draft: Wan3PrimeDraft) -> str:
    if draft.happywan_result_repeat:
        return "HappyWan Prime" if draft.model == "happywan_prime" else "HappyWan"
    return "Wan 3.0 Video Prime" if draft.model == "wan_3_prime" else "Wan 3.0 Video"


def _wan3_confirm_button(draft: Wan3PrimeDraft) -> str:
    if draft.happywan_result_repeat:
        return f"hw_result_confirm:{draft.happywan_review_token}"
    return "wan3_confirm"


def dashboard_keyboard(draft: Wan3PrimeDraft) -> types.InlineKeyboardMarkup:
    seconds = 5 if draft.duration == -1 else draft.duration
    duration_label = "⏱ Auto" if draft.duration == -1 else f"⏱ {draft.duration} с"
    rows = [
        [("📎 Материалы", "wan3_materials"), ("✏️ Промпт", "wan3_prompt")],
        [("− 1 с", f"wan3_quick_duration:{max(2, seconds - 1)}"),
         (duration_label, "wan3_duration" if draft.happywan_result_repeat else "wan3_duration_number"),
         ("+ 1 с", f"wan3_quick_duration:{min(_wan3_durations(draft)[-1], seconds + 1)}")],
        [("🔊 Звук: вкл" if draft.audio else "🔇 Звук: выкл", "wan3_toggle:audio"),
         ("⚙️ Настройки", "wan3_settings")],
    ]
    if draft.happywan_result_repeat and draft.scenario == "edit":
        del rows[1]  # HappyWan edit keeps the input clip's duration.
    if draft.scenario in {"first_frame", "first_last"} and not (draft.source_feed_gen_id or draft.trend_id):
        roles = [("Первый кадр", "wan3_media:first")]
        if draft.scenario == "first_last":
            roles.append(("Последний кадр", "wan3_media:last"))
        rows.append(roles)
    if draft.scenario == "edit" and not (draft.source_feed_gen_id or draft.trend_id):
        rows.append([("Video1 · исходное видео", "wan3_media:source_video")])
    if draft.source_feed_gen_id or draft.trend_id:
        for slot in draft.repeat_slots:
            if slot["binding"] == "upload":
                prefix = "✅ " if draft.repeat_replacements.get(slot["key"]) else "➕ "
                rows.append([(prefix + _repeat_slot_label(slot), "wan3_repeat_slot:" + slot["key"])])
    rows.extend(_repeat_photo_buttons(draft))
    if draft.happywan_result_repeat:
        if draft.happywan_repeat_revision and draft.quote_hash and draft.last_quote:
            rows.append([("▶️ Создать видео", f"hw_repeat_send:{draft.happywan_repeat_revision}")])
    else:
        rows.append([("Рассчитать стоимость", "wan3_quote")])
    rows.append([("Новая задача", "wan3_new"), ("🔙 К моделям", "video_change_model")])
    return _keyboard(rows)


def remove_keyboard(draft: Wan3PrimeDraft) -> types.InlineKeyboardMarkup:
    rows: list[list[tuple[str, str]]] = []
    for kind, values in (
        ("image", draft.reference_image_urls),
        ("video", draft.reference_video_urls),
        ("audio", draft.reference_audio_urls),
        ("file", draft.reference_file_urls),
        ("link", draft.reference_link_urls),
    ):
        row: list[tuple[str, str]] = []
        for index, _ in enumerate(values):
            row.append((f"Удалить {kind}{index + 1}", f"wan3_remove:{kind}:{index}"))
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
    if draft.first_frame_url:
        rows.append([("Удалить первый кадр", "wan3_remove:first:0")])
    if draft.last_frame_url:
        rows.append([("Удалить последний кадр", "wan3_remove:last:0")])
    rows.append([("Готово · к задаче", "wan3_dashboard")])
    return _keyboard(rows)


def _repeat_field_title(group: dict[str, Any]) -> str:
    return f"Фото {group['index'] + 1} · {group['label']}" if group.get("image_choices") else str(group["label"])


def _repeat_photo_lines(draft: Wan3PrimeDraft) -> list[str]:
    lines = []
    for group in draft.repeat_photo_fields:
        value = draft.repeat_user_values.get(group["key"], "")
        if group.get("image_choices"):
            active = next((item["label"] for item in group["image_choices"] if item["id"] == value), None)
            choice = active or ("своё фото" if value.startswith("upload:") else "выберите фото")
        else:
            choice = value or "введите значение"
        lines.append(f"{_repeat_field_title(group)}: {choice}")
    return lines


def build_review_text(draft: Wan3PrimeDraft, quote: dict[str, Any] | None = None) -> str:
    duration = "Auto" if draft.duration == -1 else f"{draft.duration}с"
    lines = [
        _wan3_draft_label(draft),
        f"Режим: {WAN3_MODE_LABELS.get(draft.scenario, draft.scenario)}",
        f"Качество: {draft.resolution}; формат: {draft.aspect_ratio}; длительность: {duration}",
        f"Image {len(draft.reference_image_urls)}, Video {len(draft.reference_video_urls)}, Audio {len(draft.reference_audio_urls)}, File {len(draft.reference_file_urls)}, Link {len(draft.reference_link_urls)}",
        f"Первый кадр: {'есть' if draft.first_frame_url else 'нет'}; последний: {'есть' if draft.last_frame_url else 'нет'}",
        (f"Аудио: {'да' if draft.audio else 'нет'}" if draft.happywan_result_repeat else
         f"Seed: {draft.seed if draft.seed is not None else 'Auto'}; аудио: {'да' if draft.audio else 'нет'}; NSFW: {'да' if draft.nsfw_checker else 'нет'}"),
        f"Client ID: {draft.client_request_id}",
    ]
    if draft.source_feed_gen_id or draft.trend_id:
        lines.append("Повтор публикации " + str(draft.trend_id or draft.source_feed_gen_id))
        for slot in draft.repeat_slots:
            if slot["binding"] == "fixed" or (slot["binding"] == "choice" and draft.repeat_photo_fields):
                continue
            state = "загружено" if draft.repeat_replacements.get(slot["key"]) else "добавьте файл"
            lines.append(_repeat_slot_label(slot) + ": " + state)
        lines.extend(_repeat_photo_lines(draft))
    if quote:
        if quote.get("tariff_missing"):
            lines.append("Стоимость: тариф для качества не настроен.")
        elif quote.get("admin_free"):
            lines.append("Стоимость: админский бесплатный запуск.")
        else:
            lines.append(f"{'Максимальный резерв' if quote.get('auto_duration') else 'Стоимость'}: {quote.get('reserve_cost')}🍌")
        input_seconds = float(quote.get("source_video_duration_seconds") or 0)
        total_seconds = float(quote.get("billing_duration_seconds") or 0)
        lines.append(f"Секунды: вход {input_seconds:g} + выход {total_seconds - input_seconds:g} = {total_seconds:g}")
        if quote.get("settlement_notice") or quote.get("auto_duration"):
            lines.append(str(quote.get("settlement_notice") or "Auto: резерв максимальный, после результата возможен возврат разницы."))
    return "\n".join(lines)


def dashboard_text(draft: Wan3PrimeDraft) -> str:
    sync_auto_scenario(draft)
    counts = [("фото", len(draft.reference_image_urls)), ("видео", len(draft.reference_video_urls)),
              ("аудио", len(draft.reference_audio_urls)), ("документ", len(draft.reference_file_urls)),
              ("ссылка", len(draft.reference_link_urls))]
    summary = ", ".join(f"{name}: {count}" for name, count in counts if count) or "пока нет"
    lines = [_wan3_draft_label(draft), "Материалы: " + summary]
    if draft.first_frame_url or draft.last_frame_url:
        lines.append(f"Первый кадр: {'есть' if draft.first_frame_url else 'нет'} · последний: {'есть' if draft.last_frame_url else 'нет'}")
    lines.append("Промпт: " + (draft.prompt[:700] if draft.prompt else "ещё не добавлен"))
    lines.append(f"{draft.resolution} · {draft.aspect_ratio} · {'Auto' if draft.duration == -1 else str(draft.duration) + ' с'}")
    if not draft.auto_mode:
        lines.append("Задача: " + WAN3_MODE_LABELS.get(draft.scenario, draft.scenario))
    if draft.source_feed_gen_id or draft.trend_id:
        lines.append("Добавьте свои материалы в отмеченные места повтора.")
        lines.extend(_repeat_photo_lines(draft))
    else:
        lines.append("\nПришлите фото, видео или альбом и напишите, что должно получиться. Можно начать только с текста.")
    if draft.happywan_result_repeat:
        lines.append("Промпт и материалы можно добавить в любом порядке. Запуск только по «Создать видео».")
        if draft.last_quote:
            lines.append(_happywan_quote_label(draft.last_quote))
        else:
            lines.append((draft.happywan_repeat_offer or {}).get("label", "Стоимость пока недоступна"))
    else:
        lines.append("Сначала рассчитаем стоимость. Запуск — только после вашего подтверждения.")
    return "\n".join(lines)


async def _show_dashboard(
    target: Any, state: FSMContext, draft: Wan3PrimeDraft, *, edit: bool = True, actor_id: int | None = None,
) -> None:
    sync_auto_scenario(draft)
    if draft.happywan_result_repeat:
        pending = (await state.get_data()).get("happywan_repeat_pending")
        if pending:
            _HAPPY_PROMPT_FRAGMENTS.cancel(tuple(pending["scope"]), pending["token"])
            await state.update_data(happywan_repeat_pending=None)
        if draft.happywan_repeat_submission:
            await _show_happywan_repeat_outcome(target, state, draft)
            return
        draft.happywan_repeat_revision = uuid.uuid4().hex[:12]
        invalidate_quote(draft)
        chat = getattr(target, "chat", None)
        inferred = getattr(chat, "id", None) if getattr(chat, "type", None) == "private" else None
        draft.happywan_repeat_offer = None
        if actor_id or inferred:
            try:
                validate_wan3_draft(draft)
            except ValueError:
                pass  # Required materials or prompt have not been added yet.
            else:
                entry_state = await state.get_state()
                entry_identity = _draft_identity(await state.get_data())
                quote, error = await _happywan_internal_quote(
                    actor_id or inferred, draft.client_request_id, build_wan3_payload(draft),
                )
                if await state.get_state() != entry_state or _draft_identity(await state.get_data()) != entry_identity:
                    return
                if quote:
                    draft.quote_hash, draft.last_quote = quote["quote_hash"], quote
                elif error:
                    draft.happywan_repeat_offer = {"label": error}
    await state.set_state(Wan3PrimeStates.dashboard)
    await state.update_data(**draft_to_state(draft), v_model=draft.model,
                            wan3_repeat_photo_index=None, wan3_repeat_slot_key="")
    text = dashboard_text(draft)
    from aiogram.exceptions import TelegramBadRequest

    editable = (edit and hasattr(target, "edit_text") and getattr(getattr(target, "from_user", None), "is_bot", True)
                and not any(getattr(target, kind, None) for kind in ("photo", "video", "document", "audio")))
    if editable:
        try:
            await target.edit_text(text, reply_markup=dashboard_keyboard(draft), parse_mode=None)
            return
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return
    await target.answer(text, reply_markup=dashboard_keyboard(draft), parse_mode=None)


def _message_file(message: types.Message) -> tuple[str, str, int, str] | None:
    photos = getattr(message, "photo", None) or []
    if photos:
        photo = photos[-1]
        return photo.file_id, "image", getattr(photo, "file_size", 0) or 0, "photo.jpg"
    for attr, kind, default_name in (
        ("video", "video", "video.mp4"),
        ("audio", "audio", "audio.mp3"),
        ("voice", "audio", "voice.ogg"),
        ("document", "file", "document"),
    ):
        item = getattr(message, attr, None)
        if item:
            return item.file_id, kind, getattr(item, "file_size", 0) or 0, getattr(item, "file_name", None) or default_name
    return None


def _looks_url(text: str) -> bool:
    return bool(re.fullmatch(r"https?://\S+", text.strip(), flags=re.IGNORECASE))


def _has_ext(filename: str, allowed: set[str]) -> bool:
    lower = filename.lower()
    return any(lower.endswith(ext) for ext in allowed)


def _media_state_for_kind(kind: str) -> State:
    return {
        "first": Wan3PrimeStates.waiting_first_frame,
        "last": Wan3PrimeStates.waiting_last_frame,
        "source_video": Wan3PrimeStates.waiting_source_video,
        "image": Wan3PrimeStates.waiting_image_reference,
        "video": Wan3PrimeStates.waiting_video_reference,
        "audio": Wan3PrimeStates.waiting_audio_reference,
        "file": Wan3PrimeStates.waiting_file_reference,
        "link": Wan3PrimeStates.waiting_link_reference,
    }[kind]


def _entry_kind_from_state(state_name: str | None) -> str:
    mapping = {
        Wan3PrimeStates.waiting_first_frame.state: "first",
        Wan3PrimeStates.waiting_last_frame.state: "last",
        Wan3PrimeStates.waiting_source_video.state: "source_video",
        Wan3PrimeStates.waiting_image_reference.state: "image",
        Wan3PrimeStates.waiting_video_reference.state: "video",
        Wan3PrimeStates.waiting_audio_reference.state: "audio",
        Wan3PrimeStates.waiting_file_reference.state: "file",
        Wan3PrimeStates.waiting_link_reference.state: "link",
    }
    return mapping.get(state_name or "", "")


def _validate_media_allowed(draft: Wan3PrimeDraft, kind: str) -> None:
    if draft.source_feed_gen_id or draft.trend_id:
        raise ValueError("Используйте пронумерованные места повтора")
    if kind in {"image", "video", "audio", "file", "link", "source_video"} and draft.scenario in {"text", "first_frame", "first_last"}:
        raise ValueError("В режиме кадров нельзя добавлять reference_* без смены режима.")
    if kind in {"first", "last"} and draft.scenario not in {"first_frame", "first_last"}:
        raise ValueError("Кадры доступны только в режимах первого/последнего кадра.")
    if kind == "last" and draft.scenario != "first_last":
        raise ValueError("Последний кадр доступен только в режиме Первый+последний.")
    if kind == "file" and draft.reference_link_urls:
        raise ValueError("Файл и ссылка взаимоисключают друг друга.")
    if kind == "link" and draft.reference_file_urls:
        raise ValueError("Файл и ссылка взаимоисключают друг друга.")


def _assign_url(draft: Wan3PrimeDraft, kind: str, url: str) -> None:
    _validate_media_allowed(draft, kind)
    if kind == "first":
        draft.first_frame_url = url
    elif kind == "last":
        draft.last_frame_url = url
    elif kind == "source_video":
        draft.reference_video_urls = [url, *draft.reference_video_urls[1:]]
    elif kind == "image":
        draft.reference_image_urls = append_ordered_slot(draft.reference_image_urls, url, limit=MAX_IMAGE_REFS, label="Image")
    elif kind == "video":
        start = 1 if draft.scenario == "edit" and draft.reference_video_urls else 0
        if len(draft.reference_video_urls) >= MAX_VIDEO_REFS:
            raise ValueError("Wan 3.0 принимает максимум 5 Video")
        values = list(draft.reference_video_urls)
        values.insert(len(values), url)
        if draft.scenario == "edit" and start == 0:
            raise ValueError("Сначала добавьте Video1 источник.")
        draft.reference_video_urls = values
    elif kind == "audio":
        draft.reference_audio_urls = append_ordered_slot(draft.reference_audio_urls, url, limit=MAX_AUDIO_REFS, label="Audio")
    elif kind == "file":
        if draft.reference_link_urls:
            raise ValueError("Файл и ссылка взаимоисключают друг друга.")
        draft.reference_file_urls = append_ordered_slot([], url, limit=MAX_FILE_REFS, label="File")
    elif kind == "link":
        if draft.reference_file_urls:
            raise ValueError("Файл и ссылка взаимоисключают друг друга.")
        draft.reference_link_urls = append_ordered_slot([], url, limit=MAX_LINK_REFS, label="Link")
    else:
        raise ValueError("Неизвестный тип медиа.")
    invalidate_quote(draft)


async def _store_or_import_media(message: types.Message, draft: Wan3PrimeDraft, kind: str) -> str:
    runtime = await _runtime()
    text = str(getattr(message, "text", "") or "").strip()
    actor_id = message.from_user.id
    if text and _looks_url(text):
        import_kind = {"first": "image", "last": "image", "source_video": "video"}.get(kind, kind)
        imported = await runtime.import_telegram_wan3_prime_reference(telegram_id=actor_id, kind=import_kind, url=text)
        return str(imported["url"])
    file_info = _message_file(message)
    if not file_info:
        raise ValueError("Пришлите файл Telegram или публичный https URL.")
    file_id, detected_kind, size, filename = file_info
    if size and size > TELEGRAM_DIRECT_DOWNLOAD_BYTES:
        raise ValueError("Telegram-файл больше 20 MB. Откройте Mini App для крупной загрузки; уже добавленные референсы сохранены.")
    expected = {"first": "image", "last": "image", "source_video": "video"}.get(kind, kind)
    if expected == "file":
        if detected_kind != "file" or not _has_ext(filename, FILE_EXTS):
            raise ValueError("Файл: docx/doc/xlsx/xls/pptx/ppt/pdf/txt/key/pages/numbers/md.")
    elif expected == "image":
        if detected_kind not in {"image", "file"} or (detected_kind == "file" and not _has_ext(filename, IMAGE_EXTS)):
            raise ValueError("Изображение: JPEG/PNG/BMP/WEBP.")
    elif expected == "video":
        if detected_kind not in {"video", "file"} or (detected_kind == "file" and not _has_ext(filename, VIDEO_EXTS)):
            raise ValueError("Видео: mp4/mov.")
    elif expected == "audio" and (detected_kind not in {"audio", "file"} or (detected_kind == "file" and not _has_ext(filename, AUDIO_EXTS))):
        raise ValueError("Аудио: wav/mp3; voice принимается как аудио и валидируется на сервере.")
    stored = await runtime.store_telegram_wan3_prime_media(
        telegram_id=actor_id,
        bot=message.bot,
        file_id=file_id,
        filename=filename,
        kind=expected,
        declared_size=size,
    )
    return str(stored["url"])


@router.callback_query(F.data.in_({"wan3_open", "v_model_wan_3_prime", "v_model_wan_3", "wan3_dashboard"}))
@_serialized_draft_edit
async def open_wan3_prime(callback: types.CallbackQuery, state: FSMContext):
    draft = draft_from_state(await state.get_data())
    selected = {"v_model_wan_3": "wan_3", "v_model_wan_3_prime": "wan_3_prime"}.get(str(callback.data))
    if selected and draft.model != selected:
        draft = Wan3PrimeDraft(model=selected)
    await _show_dashboard(callback.message, state, draft)
    await callback.answer()


@router.callback_query(F.data == "wan3_new")
async def new_wan3_prime(callback: types.CallbackQuery, state: FSMContext):
    # Signal cancellation immediately, but serialize the fresh draft commit with
    # every upload/edit. Queued messages from the previous task will be discarded.
    await state.update_data(wan3_reset_token=str(uuid.uuid4()))
    await callback.answer("Создаю новую Wan-задачу")
    async with _actor_lock(callback.from_user.id):
        previous = draft_from_state(await state.get_data())
        if previous.happywan_result_repeat:
            await _happywan_show(callback.message, state, _happywan_new(previous.model), edit=True, actor_id=callback.from_user.id)
        else:
            draft = Wan3PrimeDraft(model=previous.model)
            _new_ids(draft)
            await _show_dashboard(callback.message, state, draft)


@router.callback_query(StateFilter(*Wan3PrimeStates.__all_states__), F.data == "wan3_modes")
@_serialized_draft_edit
async def wan3_modes(callback: types.CallbackQuery, state: FSMContext):
    await state.set_state(Wan3PrimeStates.choosing_mode)
    await callback.message.edit_text("Выберите режим Wan 3.0. Несовместимые поля сохраняются в черновике режима и не будут отправлены.", reply_markup=_mode_keyboard(), parse_mode=None)
    await callback.answer()


@router.callback_query(StateFilter(*Wan3PrimeStates.__all_states__), F.data.startswith("wan3_mode:"))
@_serialized_draft_edit
async def choose_wan3_mode(callback: types.CallbackQuery, state: FSMContext):
    scenario = str(callback.data).split(":", 1)[1]
    try:
        draft = apply_wan3_mode(draft_from_state(await state.get_data()), scenario)
    except ValueError as exc:
        await callback.answer(str(exc)[:180], show_alert=True)
        return
    await _show_dashboard(callback.message, state, draft)
    await callback.answer()


@router.callback_query(StateFilter(*Wan3PrimeStates.__all_states__), F.data == "wan3_prompt")
@_serialized_draft_edit
async def ask_wan3_prompt(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    draft = draft_from_state(data)
    if draft.happywan_result_repeat:
        if draft.happywan_repeat_submission:
            await callback.answer("Этот запрос уже отправлен. Создайте новую задачу.", show_alert=True)
            return
        pending = data.get("happywan_repeat_pending")
        if pending:
            _HAPPY_PROMPT_FRAGMENTS.cancel(tuple(pending["scope"]), pending["token"])
        draft.happywan_repeat_offer = await _happywan_price_offer(
            build_wan3_payload(draft), callback.from_user.id, repeat_slots=draft.repeat_slots,
        )
        await state.update_data(**draft_to_state(draft), happywan_repeat_pending=None)
        price = (draft.happywan_repeat_offer or {}).get("label", "Стоимость пока недоступна")
        instruction = f"{price}. Отправьте промпт. Видео запустится только по кнопке «Создать видео». Части длинного промпта отправьте подряд."
    else:
        instruction = "Отправьте промпт или инструкции. Для любого режима кроме text/edit можно отправить '-' и оставить пусто."
    await state.set_state(Wan3PrimeStates.waiting_prompt)
    await callback.message.edit_text(instruction, reply_markup=_keyboard([[("Дашборд", "wan3_dashboard")]]), parse_mode=None)
    await callback.answer()


@router.message(Wan3PrimeStates.waiting_prompt, F.text)
@_serialized_draft_edit
async def wan3_prompt(message: types.Message, state: FSMContext):
    draft = draft_from_state(await state.get_data())
    raw = str(getattr(message, "text", "") or "")
    text = raw.strip()
    if draft.happywan_result_repeat:
        if text and not text.startswith("/") and not draft.happywan_repeat_submission:
            await _queue_happywan_repeat_prompt(message, state, draft, raw)
        return
    draft.prompt = "" if text == "-" and (draft.source_feed_gen_id or draft.trend_id or draft.scenario not in {"text", "edit"}) else text
    invalidate_quote(draft)
    await _show_dashboard(message, state, draft)


@router.callback_query(StateFilter(*Wan3PrimeStates.__all_states__), F.data.startswith("wan3_media:"))
@_serialized_draft_edit
async def ask_wan3_media(callback: types.CallbackQuery, state: FSMContext):
    kind = str(callback.data).split(":", 1)[1]
    draft = draft_from_state(await state.get_data())
    try:
        _validate_media_allowed(draft, kind)
    except ValueError as exc:
        await callback.answer(str(exc), show_alert=True)
        return
    await state.set_state(_media_state_for_kind(kind))
    instructions = {
        "first": "Пришлите первый кадр: фото или JPEG/PNG/BMP/WEBP документ, либо https URL.",
        "last": "Пришлите последний кадр: фото или JPEG/PNG/BMP/WEBP документ, либо https URL.",
        "source_video": "Пришлите SOURCE Video1: mp4/mov до Telegram-лимита или https URL.",
        "image": "Пришлите Image референс: JPEG/PNG/BMP/WEBP или https URL.",
        "video": "Пришлите Video референс: mp4/mov или https URL. В edit сначала нужен Video1 источник.",
        "audio": "Пришлите Audio референс: wav/mp3, voice/audio или https URL.",
        "file": "Пришлите документ docx/doc/xlsx/xls/pptx/ppt/pdf/txt/key/pages/numbers/md или https URL.",
        "link": "Пришлите публичную ссылку на страницу.",
    }[kind]
    await callback.message.edit_text(instructions, reply_markup=remove_keyboard(draft), parse_mode=None)
    await callback.answer()


@router.message(StateFilter(
    Wan3PrimeStates.waiting_first_frame,
    Wan3PrimeStates.waiting_last_frame,
    Wan3PrimeStates.waiting_source_video,
    Wan3PrimeStates.waiting_image_reference,
    Wan3PrimeStates.waiting_video_reference,
    Wan3PrimeStates.waiting_audio_reference,
    Wan3PrimeStates.waiting_file_reference,
    Wan3PrimeStates.waiting_link_reference,
))
async def receive_wan3_media(message: types.Message, state: FSMContext, raw_state: str | None = None):
    kind = _entry_kind_from_state(raw_state or await state.get_state())
    await _receive_media(message, state, kind or None)


def _detected_input_kind(message: types.Message) -> str:
    info = _message_file(message)
    if info:
        _, kind, _, filename = info
        if kind != "file":
            return kind
        for expected, extensions in (("image", IMAGE_EXTS), ("video", VIDEO_EXTS), ("audio", AUDIO_EXTS), ("file", FILE_EXTS)):
            if _has_ext(filename, extensions):
                return expected
        raise ValueError("Этот формат не поддерживается. Фото: JPG/PNG/WEBP/BMP; видео: MP4/MOV. HEIC сначала сохраните как JPG.")
    if _looks_url(str(getattr(message, "text", "") or "")):
        return "link"
    raise ValueError("Пришлите фото, видео, аудио, документ или публичную ссылку.")


async def _wan_media_flow_active(state: FSMContext, data: dict[str, Any]) -> bool:
    current_state = await state.get_state()
    return bool(current_state and current_state.startswith("Wan3PrimeStates:")) and _wan_editor_model(data)


@router.callback_query(StateFilter(*Wan3PrimeStates.__all_states__), F.data == "video_change_model")
async def leave_wan3_model_picker(callback: types.CallbackQuery, state: FSMContext):
    # Fence in-flight/queued uploads immediately, before the generic picker does
    # asynchronous work. Continue routing to the existing model-picker handler.
    await state.update_data(wan3_reset_token=str(uuid.uuid4()))
    raise SkipHandler


def _validate_media_capacity(draft: Wan3PrimeDraft, kind: str) -> None:
    slots = {
        "image": (draft.reference_image_urls, MAX_IMAGE_REFS, "Image"),
        "video": (draft.reference_video_urls, MAX_VIDEO_REFS, "Video"),
        "audio": (draft.reference_audio_urls, MAX_AUDIO_REFS, "Audio"),
    }
    if kind in slots:
        values, limit, label = slots[kind]
        if len(values) >= limit:
            raise ValueError(f"Wan 3.0 принимает максимум {limit} {label}. Удалите материал перед заменой.")


async def _receive_media(message: types.Message, state: FSMContext, explicit_kind: str | None = None) -> None:
    # Telegram album updates arrive concurrently. Serialize media writes, then
    # reload state after storage so prompt/settings edits cannot be overwritten.
    identity = _draft_identity(await state.get_data())
    async with _actor_lock(message.from_user.id):
        entry_data = await state.get_data()
        if _draft_identity(entry_data) != identity or not await _wan_media_flow_active(state, entry_data):
            await message.answer("Материал относился к предыдущей задаче. Пришлите его ещё раз для новой задачи.", parse_mode=None)
            return
        draft = draft_from_state(await state.get_data())
        progress = None
        try:
            kind = explicit_kind or _detected_input_kind(message)
            if not explicit_kind and draft.scenario in {"first_frame", "first_last"}:
                raise ValueError("Для этого фото выберите роль: первый или последний кадр в Настройках.")
            if draft.auto_mode and draft.scenario == "text":
                draft.scenario = "reference"
            _validate_media_allowed(draft, kind)
            _validate_media_capacity(draft, kind)
            await state.update_data(wan3_uploading=True)
            progress = await message.answer("📎 Материал получен. Сохраняю и проверяю…", parse_mode=None)
            url = await _store_or_import_media(message, draft, kind)
            latest = await state.get_data()
            current = draft_from_state(latest)
            if _draft_identity(latest) != identity or not await _wan_media_flow_active(state, latest):
                await message.answer("Загрузка относилась к предыдущей задаче. В новую задачу материал не добавлен.", parse_mode=None)
                return
            if current.auto_mode and current.scenario == "text":
                current.scenario = "reference"
            _assign_url(current, kind, url)
            message_id = getattr(message, "message_id", None)
            if isinstance(message_id, int):
                current.media_message_order[url] = message_id
                for name in ("reference_image_urls", "reference_video_urls", "reference_audio_urls"):
                    values = getattr(current, name)
                    start = 1 if name == "reference_video_urls" and current.scenario == "edit" else 0
                    setattr(current, name, values[:start] + sorted(values[start:], key=lambda value: current.media_message_order.get(value, 0)))
            caption = str(getattr(message, "caption", "") or "").strip()
            if caption and current.prompt == draft.prompt and not (current.source_feed_gen_id or current.trend_id):
                current.prompt = caption
            sync_auto_scenario(current)
            await _show_dashboard(progress or message, state, current)
            logger.info("Wan3 Telegram media accepted: telegram_id=%s kind=%s images=%s videos=%s",
                message.from_user.id, kind, len(current.reference_image_urls), len(current.reference_video_urls))
        except ValueError as exc:
            await message.answer(str(exc), reply_markup=dashboard_keyboard(draft_from_state(await state.get_data())), parse_mode=None)
        except Exception as exc:  # noqa: BLE001 - retain the draft and show immediate upload failure
            logger.warning("Wan3 Telegram media failed: telegram_id=%s error_type=%s", message.from_user.id, type(exc).__name__)
            await message.answer("Не удалось сохранить материал. Уже добавленные материалы и промпт сохранены. Пришлите файл ещё раз.",
                reply_markup=dashboard_keyboard(draft_from_state(await state.get_data())), parse_mode=None)
        finally:
            await state.update_data(wan3_uploading=False)


@router.message(StateFilter(Wan3PrimeStates.dashboard, Wan3PrimeStates.settings, Wan3PrimeStates.reviewing,
                            Wan3PrimeStates.waiting_prompt),
                F.photo | F.video | F.document | F.audio | F.voice | (F.text & ~F.text.startswith("/")))
async def receive_wan3_input(message: types.Message, state: FSMContext):
    text = str(getattr(message, "text", "") or "").strip()
    if _message_file(message) or _looks_url(text):
        await _receive_media(message, state)
        return
    identity = _draft_identity(await state.get_data())
    async with _actor_lock(message.from_user.id):
        current_data = await state.get_data()
        if _draft_identity(current_data) != identity or not await _wan_media_flow_active(state, current_data):
            await message.answer("Задача изменилась. Отправьте промпт для новой задачи ещё раз.", parse_mode=None)
            return
        draft = draft_from_state(await state.get_data())
        if draft.happywan_result_repeat:
            if text and not draft.happywan_repeat_submission and await state.get_state() == Wan3PrimeStates.dashboard.state:
                await _queue_happywan_repeat_prompt(message, state, draft, str(getattr(message, "text", "") or ""))
            return
        draft.prompt = text
        invalidate_quote(draft)
        await _show_dashboard(message, state, draft)


@router.callback_query(StateFilter(*Wan3PrimeStates.__all_states__), F.data == "wan3_settings")
@_serialized_draft_edit
async def show_wan3_settings(callback: types.CallbackQuery, state: FSMContext):
    draft = draft_from_state(await state.get_data())
    await state.set_state(Wan3PrimeStates.settings)
    hint = ("Для замены используйте пронумерованные места." if draft.happywan_result_repeat
            else "Роли кадров и правка видео выбираются здесь явно. Материалы сохранены.")
    await callback.message.edit_text(build_review_text(draft) + "\n\n" + hint,
        reply_markup=settings_keyboard(draft), parse_mode=None)
    await callback.answer()


@router.callback_query(StateFilter(*Wan3PrimeStates.__all_states__), F.data == "wan3_materials")
@_serialized_draft_edit
async def show_wan3_materials(callback: types.CallbackQuery, state: FSMContext):
    draft = draft_from_state(await state.get_data())
    await state.set_state(Wan3PrimeStates.dashboard)
    if draft.happywan_result_repeat:
        await callback.message.edit_text("Для замены выберите пронумерованное место.", reply_markup=dashboard_keyboard(draft))
        await callback.answer()
        return
    await callback.message.edit_text("Пришлите фото, видео, аудио, документ или альбом прямо в этот чат.\n"
        "Материалы добавятся по порядку. Ненужные можно удалить ниже; для замены удалите материал и пришлите новый.\n"
        "Telegram позволяет боту скачать файл до 20 MB. Для большего файла используйте Mini App.",
        reply_markup=remove_keyboard(draft), parse_mode=None)
    await callback.answer()


@router.callback_query(StateFilter(*Wan3PrimeStates.__all_states__), F.data.startswith("wan3_remove:"))
@_serialized_draft_edit
async def remove_wan3_media(callback: types.CallbackQuery, state: FSMContext):
    draft = draft_from_state(await state.get_data())
    _, kind, raw_index = str(callback.data).split(":", 2)
    try:
        index = int(raw_index)
        if kind == "image":
            draft.reference_image_urls = remove_ordered_slot(draft.reference_image_urls, index, label="Image")
        elif kind == "video":
            if draft.scenario == "edit" and index == 0 and draft.reference_video_urls:
                draft.reference_video_urls = ["", *draft.reference_video_urls[1:]]
            else:
                draft.reference_video_urls = remove_ordered_slot(draft.reference_video_urls, index, label="Video")
        elif kind == "audio":
            draft.reference_audio_urls = remove_ordered_slot(draft.reference_audio_urls, index, label="Audio")
        elif kind == "file":
            draft.reference_file_urls = remove_ordered_slot(draft.reference_file_urls, index, label="File")
        elif kind == "first":
            draft.first_frame_url = None
        elif kind == "last":
            draft.last_frame_url = None
        elif kind == "link":
            draft.reference_link_urls = remove_ordered_slot(draft.reference_link_urls, index, label="Link")
        else:
            raise ValueError("Неизвестный тип")
        invalidate_quote(draft)
    except ValueError as exc:
        await callback.answer(str(exc), show_alert=True)
        return
    await _show_dashboard(callback.message, state, draft)
    await callback.answer("Удалено")


@router.callback_query(StateFilter(*Wan3PrimeStates.__all_states__), F.data.startswith("wan3_set:"))
@_serialized_draft_edit
async def set_wan3_option(callback: types.CallbackQuery, state: FSMContext):
    draft = draft_from_state(await state.get_data())
    _, field, value = str(callback.data).split(":", 2)
    try:
        if field == "resolution":
            if value not in RESOLUTIONS:
                raise ValueError("Недоступное качество")
            draft.resolution = value
        elif field == "ratio":
            ratios = (*RATIOS, "21:9") if draft.happywan_result_repeat else RATIOS
            if value not in ratios or (draft.happywan_result_repeat and draft.scenario in {"edit", "extend"}):
                raise ValueError("Недоступный формат")
            draft.aspect_ratio = value
        elif field == "duration":
            duration = int(value)
            if (duration not in _wan3_durations(draft)
                    or (draft.happywan_result_repeat and draft.scenario == "edit")):
                raise ValueError(f"Auto или 2–{_wan3_durations(draft)[-1]} секунд")
            draft.duration = duration
        elif field == "seed" and value == "auto" and not draft.happywan_result_repeat:
            draft.seed = None
        else:
            raise ValueError("Неизвестная настройка")
        invalidate_quote(draft)
    except ValueError as exc:
        await callback.answer(str(exc), show_alert=True)
        return
    await _show_dashboard(callback.message, state, draft)
    await callback.answer()


@router.callback_query(StateFilter(*Wan3PrimeStates.__all_states__), F.data.startswith("wan3_toggle:"))
@_serialized_draft_edit
async def toggle_wan3_option(callback: types.CallbackQuery, state: FSMContext):
    draft = draft_from_state(await state.get_data())
    field = str(callback.data).split(":", 1)[1]
    if field == "audio":
        draft.audio = not draft.audio
    elif field == "nsfw" and not draft.happywan_result_repeat:
        draft.nsfw_checker = not draft.nsfw_checker
    else:
        await callback.answer("Неизвестная настройка", show_alert=True)
        return
    invalidate_quote(draft)
    await _show_dashboard(callback.message, state, draft)
    await callback.answer()


@router.callback_query(StateFilter(*Wan3PrimeStates.__all_states__), F.data == "wan3_seed")
@_serialized_draft_edit
async def ask_wan3_seed(callback: types.CallbackQuery, state: FSMContext):
    if draft_from_state(await state.get_data()).happywan_result_repeat:
        await callback.answer("Эта настройка недоступна для HappyWan.", show_alert=True)
        return
    await state.set_state(Wan3PrimeStates.waiting_seed)
    await callback.message.edit_text("Введите seed целым числом 0..2147483647 или '-' для Auto.", reply_markup=_keyboard([[("Дашборд", "wan3_dashboard")]]), parse_mode=None)
    await callback.answer()


@router.message(Wan3PrimeStates.waiting_seed)
@_serialized_draft_edit
async def receive_wan3_seed(message: types.Message, state: FSMContext):
    draft = draft_from_state(await state.get_data())
    if draft.happywan_result_repeat:
        await _show_dashboard(message, state, draft)
        return
    text = str(getattr(message, "text", "") or "").strip()
    try:
        if text == "-":
            draft.seed = None
        elif not re.fullmatch(r"\d+", text):
            raise ValueError("Seed должен быть целым числом 0..2147483647.")
        else:
            value = int(text)
            if not 0 <= value <= Wan3PrimeService.MAX_SEED:
                raise ValueError("Seed должен быть 0..2147483647.")
            draft.seed = value
        invalidate_quote(draft)
    except ValueError as exc:
        await message.answer(str(exc), parse_mode=None)
        return
    await _show_dashboard(message, state, draft)


def _happywan_time_rows(current: int, prefix: str) -> list[list[tuple[str, str]]]:
    # Common shortcuts only. Every supported second can also be typed directly.
    return [
        [(("✓ " if value == current else "") + f"{value} с", f"{prefix}{value}")
         for value in group if value in HAPPYWAN_SECONDS]
        for group in ((2, 5, 10, 15), (20, 25, 30, 45))
    ]


def _happywan_time_text(current: int) -> str:
    selected = "Auto" if current == -1 else f"{current} с"
    return (f"⏱ Длительность видео · {selected}\n\n"
            f"Выберите время кнопкой или отправьте число от {HAPPYWAN_SECONDS[0]} до {HAPPYWAN_SECONDS[-1]}.\n"
            "Auto — модель выберет длительность сама.")


def duration_keyboard(draft: Wan3PrimeDraft) -> types.InlineKeyboardMarkup:
    value = 5 if draft.duration == -1 else draft.duration
    return _keyboard([
        [("−", f"wan3_duration_step:{max(2, value - 1)}"),
         (f"{value} с · ввести число", "wan3_duration_number"),
         ("+", f"wan3_duration_step:{min(_wan3_durations(draft)[-1], value + 1)}")],
        *(_happywan_time_rows(draft.duration, "wan3_quick_duration:") if draft.happywan_result_repeat else []),
        [("✓ Auto" if draft.duration == -1 else "Auto", "wan3_duration_step:-1")],
        [("Готово · к задаче", "wan3_dashboard")],
    ])


async def _show_duration(callback, state, draft):
    await state.set_state(Wan3PrimeStates.waiting_duration)
    from aiogram.exceptions import TelegramBadRequest

    try:
        await callback.message.edit_text(
            _happywan_time_text(draft.duration) if draft.happywan_result_repeat else
            "Длительность: " + ("Auto" if draft.duration == -1 else f"{draft.duration} с")
            + "\nИспользуйте −/+ или отправьте целое число 2..30. Auto выбирается отдельно."
            + "\nИсходное видео + результат: не более 30 с. Точную совместимость и стоимость проверит расчёт.",
            reply_markup=duration_keyboard(draft), parse_mode=None,
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise
    await callback.answer()


@router.callback_query(StateFilter(*Wan3PrimeStates.__all_states__), F.data.in_({"wan3_duration", "wan3_duration_number"}))
@_serialized_draft_edit
async def ask_wan3_duration(callback: types.CallbackQuery, state: FSMContext):
    draft = draft_from_state(await state.get_data())
    if draft.happywan_result_repeat and draft.scenario == "edit":
        await callback.answer("Длительность берётся из исходного видео.", show_alert=True)
        return
    if callback.data == "wan3_duration_number":
        limit = _wan3_durations(draft)[-1]
        await state.set_state(Wan3PrimeStates.waiting_duration)
        await callback.message.edit_text(f"Введите целое число от 2 до {limit} секунд. Auto доступно в Настройках.",
            reply_markup=_keyboard([[("Назад к задаче", "wan3_dashboard")]]), parse_mode=None)
        await callback.answer()
        return
    await _show_duration(callback, state, draft)


@router.callback_query(StateFilter(*Wan3PrimeStates.__all_states__), F.data.startswith("wan3_duration_step:") | F.data.startswith("wan3_quick_duration:"))
@_serialized_draft_edit
async def step_wan3_duration(callback: types.CallbackQuery, state: FSMContext):
    draft = draft_from_state(await state.get_data())
    if draft.happywan_result_repeat and draft.scenario == "edit":
        await callback.answer("Длительность берётся из исходного видео.", show_alert=True)
        return
    try:
        value = int(callback.data.split(":", 1)[1])
        if value not in _wan3_durations(draft):
            raise ValueError
    except (ValueError, TypeError):
        await callback.answer(f"Длительность: Auto или 2..{_wan3_durations(draft)[-1]} секунд.", show_alert=True)
        return
    if value == draft.duration:
        await callback.answer("Длительность уже выбрана")
        return
    draft.duration = value
    invalidate_quote(draft)
    await state.update_data(**draft_to_state(draft))
    if callback.data.startswith("wan3_quick_duration:"):
        await _show_dashboard(callback.message, state, draft, actor_id=callback.from_user.id)
        await callback.answer("Длительность обновлена." if draft.happywan_result_repeat
                              else "Длительность обновлена. Стоимость нужно пересчитать.")
    else:
        await _show_duration(callback, state, draft)


@router.message(Wan3PrimeStates.waiting_duration)
@_serialized_draft_edit
async def receive_wan3_duration(message: types.Message, state: FSMContext):
    draft = draft_from_state(await state.get_data())
    if draft.happywan_result_repeat and draft.scenario == "edit":
        await _show_dashboard(message, state, draft)
        return
    text = str(getattr(message, "text", "") or "").strip()
    try:
        if not re.fullmatch(r"-?\d+", text):
            raise ValueError("Длительность должна быть целым числом.")
        value = int(text)
        if value not in _wan3_durations(draft):
            raise ValueError(f"Длительность: -1 Auto или 2..{_wan3_durations(draft)[-1]} секунд.")
        draft.duration = value
        invalidate_quote(draft)
    except ValueError as exc:
        await message.answer(str(exc), parse_mode=None)
        return
    await _show_dashboard(message, state, draft, actor_id=message.from_user.id)


@router.callback_query(StateFilter(*Wan3PrimeStates.__all_states__), F.data == "wan3_quote")
async def quote_wan3_prime(callback: types.CallbackQuery, state: FSMContext):
    if (await state.get_data()).get("wan3_uploading"):
        await callback.answer("Дождитесь сохранения материалов", show_alert=True)
        return
    draft = draft_from_state(await state.get_data())
    if draft.model in {"happywan", "happywan_prime"}:
        await callback.answer("Используйте «Создать видео» после проверки цены.", show_alert=True)
        return
    try:
        validate_wan3_draft(draft)
    except ValueError as exc:
        await callback.answer(str(exc), show_alert=True)
        return
    identity = _draft_identity(await state.get_data())
    runtime = await _runtime()
    try:
        quote = await runtime.quote_telegram_wan3_prime(
            telegram_id=callback.from_user.id,
            client_request_id=draft.client_request_id,
            recipe=build_wan3_payload(draft),
        )
    except (ValueError, RuntimeError):
        await callback.message.answer("Не удалось проверить материалы и настройки. Проверьте файлы и попробуйте снова.", parse_mode=None)
        await callback.answer("Проверьте материалы и настройки", show_alert=True)
        return
    except Exception as exc:  # noqa: BLE001 - user boundary retains the draft on infrastructure errors
        logger.warning("Wan3 Telegram quote deferred: telegram_id=%s error_type=%s", callback.from_user.id, type(exc).__name__)
        await callback.answer("Не удалось получить расчёт. Черновик сохранён.", show_alert=True)
        return
    async with _actor_lock(callback.from_user.id):
        current = draft_from_state(await state.get_data())
        if _draft_identity(await state.get_data()) != identity or current.client_request_id != draft.client_request_id or build_wan3_payload(current) != build_wan3_payload(draft) or (await state.get_data()).get("wan3_uploading"):
            await callback.answer("Материалы или промпт изменились. Рассчитайте стоимость заново.", show_alert=True)
            return
        draft = current
        draft.quote_hash = str(quote.get("quote_hash") or "") or None
        draft.last_quote = dict(quote)
        if draft.happywan_result_repeat:
            draft.happywan_review_token = uuid.uuid4().hex
        await state.set_state(Wan3PrimeStates.reviewing)
        await state.update_data(**draft_to_state(draft))
        await callback.message.edit_text(
            build_review_text(draft, quote),
            reply_markup=_keyboard([[("▶️ Подтвердить запуск", _wan3_confirm_button(draft))],
                                    [("Дашборд", "wan3_dashboard")]]),
            parse_mode=None,
        )
    await callback.answer("Проверьте расчёт")


@router.callback_query(StateFilter(*Wan3PrimeStates.__all_states__),
                       (F.data == "wan3_confirm") | F.data.startswith("hw_result_confirm:"))
async def confirm_wan3_prime(callback: types.CallbackQuery, state: FSMContext):
    actor_id = callback.from_user.id
    draft = draft_from_state(await state.get_data())
    if draft.model in {"happywan", "happywan_prime"}:
        await callback.answer("Эта кнопка устарела. Используйте последнее сообщение.", show_alert=True)
        return
    if not draft.quote_hash or callback.data != _wan3_confirm_button(draft):
        await callback.answer("Сначала обновите расчёт стоимости.", show_alert=True)
        return
    lock = _actor_lock(actor_id)
    if lock.locked():
        await callback.answer("Запуск уже отправляется. Повтор использует тот же ключ.", show_alert=True)
        return
    async with lock:
        try:
            runtime = await _runtime()
            result = await runtime.launch_telegram_wan3_prime(
                telegram_id=actor_id,
                client_request_id=draft.client_request_id,
                idempotency_key=draft.idempotency_key,
                quote_hash=draft.quote_hash,
                recipe=build_wan3_payload(draft),
            )
        except Wan3PrimeLifecycleError as exc:
            logger.warning(
                "Wan3 Telegram confirm rejected: telegram_id=%s client_request_id=%s code=%s error_type=%s",
                actor_id, draft.client_request_id, exc.code, type(exc).__name__,
            )
            if exc.code in {"stale_quote", "missing_quote"}:
                invalidate_quote(draft)
                await state.update_data(**draft_to_state(draft))
                message = "Расчёт устарел. Вернитесь в дашборд и рассчитайте стоимость заново."
            elif exc.code == "insufficient_credits":
                message = "Недостаточно кредитов для запуска. Пополните баланс."
            elif exc.code == "idempotency_conflict":
                message = "Ключ уже связан с другой задачей. Откройте новую задачу."
            else:
                message = "Не удалось подтвердить запуск. Проверьте материалы и настройки."
            await callback.answer(message, show_alert=True)
            return
        except Wan3PrimeValidationError as exc:
            detail = str(exc)
            if detail == "Result storage capacity is full; no funds were charged":
                reason = "result_capacity_full"
                message = ("Хранилище результатов Wan 3.0 временно заполнено. "
                           "Запуск не выполнен, списаний нет. Повторите позже.")
            elif detail == "Not enough result storage space; no funds were charged":
                reason = "result_disk_space_low"
                message = ("На сервере недостаточно места для результата Wan 3.0. "
                           "Запуск не выполнен, списаний нет. Повторите позже.")
            else:
                reason = "media_or_recipe_validation"
                message = "Не удалось подтвердить запуск. Проверьте референсы и обновите расчёт."
            logger.warning(
                "Wan3 Telegram confirm validation rejected: telegram_id=%s "
                "client_request_id=%s error_type=%s status=%s reason=%s",
                actor_id, draft.client_request_id, type(exc).__name__, exc.status, reason,
            )
            await callback.answer(message, show_alert=True)
            return
        except Exception as exc:  # retry with the same idempotency key
            logger.exception(
                "Wan3 Telegram confirm failed: telegram_id=%s client_request_id=%s error_type=%s",
                actor_id, draft.client_request_id, type(exc).__name__,
            )
            await callback.answer("Не удалось подтвердить запуск. Ключ сохранён; повторите подтверждение.", show_alert=True)
            return
    status = str(result.get("status") or "unknown")
    internal_task_id = result.get("internal_task_id") or "неизвестен"
    status_text = {
        "queued": "Поставлено в очередь",
        "accepted": "Видео принято в обработку",
        "unknown": "Статус отправки неизвестен; восстановление продолжится по ID",
        "done": "Уже готово",
        "failed": "Не удалось создать видео",
    }.get(status, f"Статус: {status}")
    await callback.message.edit_text(
        f"{_wan3_draft_label(draft) if draft.happywan_result_repeat else 'Wan 3.0'}\n{status_text}\n"
        f"Task ID: {internal_task_id}\nClient ID: {draft.client_request_id}",
        reply_markup=_keyboard([[("Проверить этот запуск", _wan3_confirm_button(draft))]] if status == "unknown"
            else [[("Новая задача", "wan3_new")], [("Дашборд", "wan3_dashboard")]]),
        parse_mode=None,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("wan3_recipe:"))
async def restore_wan3_owner_recipe(callback: types.CallbackQuery, state: FSMContext):
    from bot.services.happywan_preview import is_happywan_model

    task_id = str(callback.data).split(":", 1)[1]
    runtime = await _runtime()
    try:
        response = await runtime.owner_telegram_wan3_prime_recipe(telegram_id=callback.from_user.id, task_id=task_id)
        if not isinstance(response, dict):
            raise TypeError("Invalid owner recipe")
        recipe = response.get("recipe", response)
        if not isinstance(recipe, dict) or not recipe.get("scenario"):
            raise ValueError("Incomplete owner recipe")
    except Exception:  # noqa: BLE001 - FSM boundary preserves draft and reports safe failure
        await callback.answer("Не удалось восстановить рецепт.", show_alert=True)
        return
    if is_happywan_model(recipe.get("model")):
        await restore_happywan_owner_recipe(callback, state)
        return
    if recipe.get("source_feed_gen_id") or recipe.get("trend_id"):
        try:
            if recipe.get("trend_id"):
                plan = await runtime.trend_plan_telegram_wan3_prime(telegram_id=callback.from_user.id, trend_id=recipe["trend_id"])
            else:
                plan = await runtime.repeat_plan_telegram_wan3_prime(telegram_id=callback.from_user.id, source_id=recipe["source_feed_gen_id"])
            draft = _draft_from_repeat_plan(plan, recipe)
            await _show_dashboard(callback.message, state, draft)
            await callback.answer()
        except (ValueError, RuntimeError):
            await callback.answer("Повтор недоступен. Откройте публикацию заново.", show_alert=True)
        return
    draft = Wan3PrimeDraft(
        model=str(recipe.get("model") or "wan_3_prime"),
        auto_mode=str(recipe.get("scenario")) not in {"first_frame", "first_last", "edit"},
        scenario=str(recipe.get("scenario") or "text"),
        prompt=str(recipe.get("prompt") or ""),
        first_frame_url=recipe.get("first_frame_url"),
        last_frame_url=recipe.get("last_frame_url"),
        reference_image_urls=list(recipe.get("reference_image_urls") or []),
        reference_video_urls=list(recipe.get("reference_video_urls") or []),
        reference_audio_urls=list(recipe.get("reference_audio_urls") or []),
        reference_file_urls=list(recipe.get("reference_file_urls") or []),
        reference_link_urls=list(recipe.get("reference_link_urls") or []),
        resolution=str(recipe.get("resolution") or "1080P"),
        aspect_ratio=str(recipe.get("aspect_ratio") or "adaptive"),
        duration=int(recipe.get("duration") or 5),
        audio=bool(recipe.get("audio", True)),
        seed=recipe.get("seed"),
        nsfw_checker=bool(recipe.get("nsfw_checker", False)),
    )
    await _show_dashboard(callback.message, state, draft)
    await callback.answer("Рецепт восстановлен")


__all__ = [
    "Wan3PrimeDraft",
    "Wan3PrimeStates",
    "append_ordered_slot",
    "apply_wan3_mode",
    "build_review_text",
    "build_wan3_payload",
    "confirm_wan3_prime",
    "draft_from_state",
    "draft_to_state",
    "open_wan3_prime",
    "quote_wan3_prime",
    "receive_wan3_media",
    "receive_wan3_seed",
    "remove_ordered_slot",
    "router",
    "validate_wan3_draft",
]


def _repeat_slot_label(slot: dict[str, Any]) -> str:
    if slot.get("label"):
        return str(slot["label"])
    if slot["role"] == "first_frame":
        return "Первый кадр"
    if slot["role"] == "last_frame":
        return "Последний кадр"
    prefix = {"image": "Image", "video": "Video", "audio": "Audio", "file": "Документ ", "link": "Страница "}[slot["kind"]]
    return prefix + str(slot["index"] + 1) + (" (исходник)" if slot["role"] == "source_video" else "")


def _photo_choice_token(draft: Wan3PrimeDraft) -> str:
    return draft.client_request_id.replace("-", "")[:12]


def _repeat_photo_buttons(draft: Wan3PrimeDraft) -> list[list[tuple[str, str]]]:
    token = _photo_choice_token(draft)
    return [
        [(f"{'✅' if draft.repeat_user_values.get(group['key']) else '➕'} {_repeat_field_title(group)}",
          f"hw_repeat_photo:{token}:{index}:open")]
        for index, group in enumerate(draft.repeat_photo_fields)
    ]


@router.callback_query(StateFilter(*Wan3PrimeStates.__all_states__), F.data.startswith("hw_repeat_photo:"))
@_serialized_draft_edit
async def choose_wan3_repeat_photo(callback: types.CallbackQuery, state: FSMContext):
    draft = draft_from_state(await state.get_data())
    try:
        _, token, index, action = str(callback.data).split(":")
        index = int(index)
        if token != _photo_choice_token(draft) or index < 0:
            raise ValueError
        group = draft.repeat_photo_fields[index]
        prefix = f"hw_repeat_photo:{token}:{index}:"
        if not group.get("image_choices"):
            choices = group.get("choices") or []
            if action == "open" and choices:
                await state.set_state(Wan3PrimeStates.dashboard)
                await state.update_data(wan3_repeat_photo_index=None, wan3_repeat_slot_key="")
                rows = [[(value, prefix + str(pos))] for pos, value in enumerate(choices)]
                rows.append([("Назад", "wan3_dashboard")])
                await callback.message.edit_text(
                    f"Выберите значение для «{group['label']}».", reply_markup=_keyboard(rows), parse_mode=None,
                )
            elif action == "open":
                await state.update_data(wan3_repeat_slot_key="", wan3_repeat_photo_index=index)
                await state.set_state(Wan3PrimeStates.waiting_repeat_input)
                expected = "число" if group.get("type") == "number" else "значение"
                await callback.message.edit_text(
                    f"Отправьте {expected} для «{group['label']}».",
                    reply_markup=_keyboard([[("Назад", "wan3_dashboard")]]), parse_mode=None,
                )
            elif action.isascii() and action.isdigit() and choices:
                draft.repeat_user_values[group["key"]] = validate_repeat_scalar_value(group, choices[int(action)])
                invalidate_quote(draft)
                await _show_dashboard(callback.message, state, draft)
            else:
                raise ValueError
            await callback.answer()
            return
        if action == "open":
            await state.set_state(Wan3PrimeStates.dashboard)
            await state.update_data(wan3_repeat_photo_index=None)
            rows = [[(item["label"], prefix + str(pos))] for pos, item in enumerate(group["image_choices"])]
            if group["allow_custom_image"]:
                rows.append([("Загрузить своё фото", prefix + "own")])
            rows.append([("Назад", "wan3_dashboard")])
            await callback.message.edit_text(
                f"Фото {group['index'] + 1} · {group['label']}. Выберите вариант.",
                reply_markup=_keyboard(rows), parse_mode=None,
            )
        elif action == "own" and group["allow_custom_image"]:
            await state.update_data(wan3_repeat_slot_key="", wan3_repeat_photo_index=index)
            await state.set_state(Wan3PrimeStates.waiting_repeat_input)
            await callback.message.edit_text(
                f"Отправьте своё фото для «{group['label']}» (Фото {group['index'] + 1}).",
                reply_markup=_keyboard([[("Назад", prefix + "open")]]), parse_mode=None,
            )
        elif action.isascii() and action.isdigit():
            value = group["image_choices"][int(action)]["id"]
            draft.repeat_user_values[group["key"]] = value
            invalidate_quote(draft)
            await state.update_data(wan3_repeat_photo_index=None)
            await _show_dashboard(callback.message, state, draft)
        else:
            raise ValueError
    except (ValueError, IndexError):
        await callback.answer("Вариант недоступен. Откройте настройки заново.", show_alert=True)
        return
    await callback.answer()


def _draft_from_repeat_plan(plan: dict, own_request: dict | None = None) -> Wan3PrimeDraft:
    allowed = {"model", "scenario", "prompt", "resolution", "aspect_ratio", "duration", "audio", "nsfw_checker", "seed"}
    recipe = {key: value for key, value in plan["recipe"].items() if key in allowed}
    if own_request:
        recipe.update({key: value for key, value in own_request.items() if key in allowed and key not in {"scenario", "model"}})
    draft = Wan3PrimeDraft(**recipe)
    draft.source_feed_gen_id = plan.get("source_feed_gen_id")
    draft.trend_id = plan.get("trend_id")
    draft.repeat_plan_hash = plan["repeat_plan_hash"]
    draft.repeat_slots = plan["slots"]
    draft.repeat_replacements = dict((own_request or {}).get("repeat_replacements") or {})
    if draft.model in {"happywan", "happywan_prime"}:
        draft.happywan_result_repeat = True
        groups = {item["key"]: item for item in plan.get("repeat_user_fields") or [] if item.get("image_choices")}
        for slot in draft.repeat_slots:
            group = groups.get(slot.get("choice_key")) if slot["binding"] == "choice" else None
            if group is not None:
                draft.repeat_photo_fields.append({
                    "key": group["key"], "label": group["label"], "index": slot["index"],
                    "allow_custom_image": group.get("allow_custom_image") is True,
                    "image_choices": [{"id": item["id"], "label": item["label"]} for item in group["image_choices"]],
                })
    if draft.trend_id:
        for parameter in plan.get("repeat_user_fields") or []:
            if not parameter.get("image_choices"):
                draft.repeat_photo_fields.append({
                    "key": parameter["key"], "label": parameter["label"], "type": parameter.get("type", "text"),
                    "required": parameter.get("required", True), "choices": list(parameter.get("choices") or []),
                })
    saved = (own_request or {}).get("repeat_user_values")
    if isinstance(saved, dict):
        draft.repeat_user_values = {group["key"]: saved[group["key"]] for group in draft.repeat_photo_fields
                                    if isinstance(saved.get(group["key"]), str)}
    return draft


@router.callback_query(F.data.startswith("wan3_repeat:"))
async def open_wan3_shared_repeat(callback: types.CallbackQuery, state: FSMContext):
    runtime = await _runtime()
    try:
        plan = await runtime.repeat_plan_telegram_wan3_prime(telegram_id=callback.from_user.id, source_id=int(str(callback.data).split(":", 1)[1]))
        await _show_dashboard(callback.message, state, _draft_from_repeat_plan(plan), actor_id=callback.from_user.id)
        await callback.answer()
    except (ValueError, RuntimeError):
        await callback.answer("Повтор больше недоступен", show_alert=True)


@router.callback_query(StateFilter(*Wan3PrimeStates.__all_states__), F.data.startswith("wan3_repeat_slot:"))
@_serialized_draft_edit
async def ask_wan3_repeat_slot(callback: types.CallbackQuery, state: FSMContext):
    draft = draft_from_state(await state.get_data())
    key = str(callback.data).split(":", 1)[1]
    slot = next((item for item in draft.repeat_slots if item["key"] == key and item["binding"] == "upload"), None)
    if not slot:
        await callback.answer("Это место нельзя заменить", show_alert=True)
        return
    await state.update_data(wan3_repeat_slot_key=key, wan3_repeat_photo_index=None)
    await state.set_state(Wan3PrimeStates.waiting_repeat_input)
    await callback.message.edit_text("Пришлите ваш материал для " + _repeat_slot_label(slot) + ". Новый файл заменит предыдущий в этом месте.",
        reply_markup=_keyboard([[("Назад", "wan3_dashboard")]]), parse_mode=None)
    await callback.answer()


@router.message(Wan3PrimeStates.waiting_repeat_input)
@_serialized_draft_edit
async def receive_wan3_repeat_slot(message: types.Message, state: FSMContext):
    data = await state.get_data()
    draft = draft_from_state(data)
    index = data.get("wan3_repeat_photo_index")
    if isinstance(index, int) and not isinstance(index, bool) and 0 <= index < len(draft.repeat_photo_fields):
        group = draft.repeat_photo_fields[index]
        if not group.get("image_choices"):
            try:
                value = validate_repeat_scalar_value(group, getattr(message, "text", None))
            except ValueError as exc:
                await message.answer(str(exc), parse_mode=None)
                return
            draft.repeat_user_values[group["key"]] = value
            invalidate_quote(draft)
            await _show_dashboard(message, state, draft)
            return
        from bot.handlers.generation import _save_reference_image_from_message
        from bot.services.media_input_utils import reference_upload_owner_telegram_id

        if not group["allow_custom_image"]:
            await _show_dashboard(message, state, draft)
            return
        media = _message_file(message)
        if media and media[2] > TELEGRAM_DIRECT_DOWNLOAD_BYTES:
            await message.answer("Фото больше 20 МБ. Отправьте его как фото или загрузите в мини-приложении.")
            return
        url, error = await _save_reference_image_from_message(message, original_filename_prefix="happywan_repeat")
        current = await state.get_data()
        if _draft_identity(current) != _draft_identity(data) or not await _wan_media_flow_active(state, current):
            return
        if not url or reference_upload_owner_telegram_id(url) != message.from_user.id:
            await message.answer(error or "Не удалось сохранить своё фото. Попробуйте ещё раз.")
            return
        draft.repeat_user_values[group["key"]] = "upload:" + url
        invalidate_quote(draft)
        await state.update_data(wan3_repeat_photo_index=None)
        await _show_dashboard(message, state, draft)
        return
    slot = next((item for item in draft.repeat_slots if item["key"] == data.get("wan3_repeat_slot_key") and item["binding"] == "upload"), None)
    if not slot:
        await _show_dashboard(message, state, draft)
        return
    try:
        url = await _store_or_import_media(message, draft, slot["kind"])
    except (ValueError, RuntimeError) as exc:
        await message.answer(str(exc), parse_mode=None)
        return
    draft.repeat_replacements[slot["key"]] = url
    invalidate_quote(draft)
    await _show_dashboard(message, state, draft)


@router.callback_query(F.data.startswith("wan3_trend:"))
async def open_wan3_curated_trend(callback: types.CallbackQuery, state: FSMContext):
    runtime = await _runtime()
    try:
        plan = await runtime.trend_plan_telegram_wan3_prime(telegram_id=callback.from_user.id, trend_id=int(str(callback.data).split(":", 1)[1]))
        await _show_dashboard(callback.message, state, _draft_from_repeat_plan(plan), actor_id=callback.from_user.id)
        await callback.answer()
    except (ValueError, RuntimeError):
        await callback.answer("Тренд больше недоступен", show_alert=True)




# HappyWan shares storage and durable lifecycle, not WAN3 modes.
class HappyWanPreviewStates(StatesGroup):
    editing = State()


_HAPPY_MODES = {
    "reference": "По референсам", "text": "По тексту", "frames": "По кадрам",
    "edit": "Правка видео", "extend": "Продолжить видео",
}
_HAPPY_FIELDS = {
    "image": "reference_image_urls", "video": "reference_video_urls",
    "audio": "reference_audio_urls", "first": "first_frame_url", "last": "last_frame_url",
}


def _happywan_admin(user_id):
    from bot.config import config

    return config.is_admin(user_id)


def _happywan_available(model, user_id):
    from bot.services.happywan_preview import can_use_happywan
    from bot.services.preset_manager import preset_manager

    return can_use_happywan(model, _happywan_admin(user_id), preset_manager.get_price_config())


def _happywan_new(model):
    from bot.services.happywan_settings import read_model_config
    from bot.services.preset_manager import preset_manager

    defaults = read_model_config(preset_manager.get_price_config(), model)["defaults"]
    return {
        "id": uuid.uuid4().hex, "revision": uuid.uuid4().hex[:12], "recipe": {
            "model": model, **defaults, "output_format": "mp4", "return_last_frame": False,
            "nsfw_checker": True, "prompt": "", "reference_image_urls": [],
            "reference_video_urls": [], "reference_audio_urls": [],
            "first_frame_url": None, "last_frame_url": None,
        }, "pro": False, "quote_hash": None, "attempted": False, "status": None,
        "input_kind": None, "media_order": {}, "auto_prompt": model == "happywan",
    }


_HAPPY_RESULT_MEDIA = ("reference_image_urls", "reference_video_urls", "reference_audio_urls")
_HAPPY_RESULT_FIELDS = (
    "prompt", "scenario", "duration", "aspect_ratio", "resolution", "audio",
    "first_frame_url", "last_frame_url",
)


def _happywan_result_draft(model, saved):
    if saved.get("scenario") not in _HAPPY_MODES or not isinstance(saved.get("prompt"), str):
        raise ValueError("Incomplete owner recipe")
    draft = _happywan_new(model)
    recipe = draft["recipe"]
    recipe.update({field: saved[field] for field in _HAPPY_RESULT_FIELDS})
    for media_field in _HAPPY_RESULT_MEDIA:
        urls = saved[media_field]
        if not isinstance(urls, list) or not all(isinstance(url, str) for url in urls):
            raise ValueError("Incomplete owner media")
        recipe[media_field] = list(urls)

    # Saved order precedes anything the user attaches to the restored draft.
    # Saved URLs must sort before positive Telegram message IDs.
    for media_field in _HAPPY_RESULT_MEDIA:
        draft["media_order"].update(
            {url: index - len(recipe[media_field]) for index, url in enumerate(recipe[media_field])}
        )
    draft["prompt_locked"] = True
    draft["auto_prompt"] = False
    draft["pro"] = True
    return draft


@router.callback_query(F.data.startswith("happywan_recipe:"))
async def restore_happywan_owner_recipe(callback: types.CallbackQuery, state: FSMContext):
    from bot.services.happywan_preview import model_key

    task_id = str(callback.data).split(":", 1)[1]
    actor_id = callback.from_user.id
    chat = getattr(callback.message, "chat", None)
    if (callback.message is None or isinstance(callback.message, types.InaccessibleMessage)
            or getattr(chat, "type", None) != "private" or chat.id != actor_id):
        await callback.answer("Откройте результат в личном чате с ботом.", show_alert=True)
        return
    async with _actor_lock(actor_id):
        previous = (await state.get_data()).get("happywan_preview") or {}
        if previous.get("attempted") and previous.get("status") in {None, "unknown"}:
            await callback.answer("Сначала проверьте предыдущий запуск.", show_alert=True)
            return
        if previous.get("prompt_pending"):
            await callback.answer("Дождитесь сохранения текущего описания.", show_alert=True)
            return
        try:
            runtime = await _runtime()
            saved = await runtime.owner_telegram_completed_happywan_recipe(telegram_id=actor_id, task_id=task_id)
            model = model_key(saved.get("model"))
            if not _happywan_available(model, actor_id):
                await callback.answer("Модель недоступна.", show_alert=True)
                return
            source_id, trend_id = saved.get("source_feed_gen_id"), saved.get("trend_id")
            if source_id or trend_id:
                # A published source may contain consented assets owned by someone else.
                # Re-enter the existing slot editor; do not copy hidden media or prompts.
                if source_id and trend_id:
                    raise ValueError("Ambiguous repeat origin")
                if trend_id:
                    plan = await runtime.trend_plan_telegram_wan3_prime(telegram_id=actor_id, trend_id=trend_id)
                else:
                    plan = await runtime.repeat_plan_telegram_wan3_prime(telegram_id=actor_id, source_id=source_id)
                if (plan["repeat_plan_hash"] != saved.get("repeat_plan_hash")
                        or model_key(plan["recipe"]["model"]) != model):
                    await callback.answer("Исходник изменился. Откройте повтор заново.", show_alert=True)
                    return
                repeat = _draft_from_repeat_plan(plan, saved)
            else:
                repeat = None
                draft = _happywan_result_draft(model, saved)
        except Exception:  # noqa: BLE001 - do not reveal owner or task state
            await callback.answer("Не удалось восстановить рецепт.", show_alert=True)
            return
        # The result might be a video, a document, or a download link message.
        # Always open a separate draft and keep the original result intact.
        if repeat is not None:
            await _show_dashboard(callback.message, state, repeat, edit=False, actor_id=actor_id)
        else:
            await _happywan_show(callback.message, state, draft, actor_id=callback.from_user.id)
    await callback.answer("Рецепт восстановлен")


async def _happywan_price_offer(recipe, actor_id, *, repeat_slots=()):
    from bot.creator_tariff import get_actor_tariff
    from bot.services.happywan_billing import MAX_SECONDS
    from bot.services.happywan_settings import quote_from_config
    from bot.services.preset_manager import preset_manager

    if not actor_id:
        return None
    try:
        admin = _happywan_admin(actor_id)
        tariff = "standard" if admin else await get_actor_tariff(actor_id)
        video = bool(recipe.get("reference_video_urls")) or any(slot["kind"] == "video" for slot in repeat_slots)
        duration = -1 if recipe["scenario"] == "edit" else recipe["duration"]
        upper = duration == -1 or video
        quote = quote_from_config(
            preset_manager.get_price_config(), key=recipe["model"], resolution=recipe["resolution"],
            duration=duration, video_durations=[MAX_SECONDS] if video else [], tariff=tariff,
        )
        return {
            "cap": 0.0 if admin else float(quote.reserve),
            "label": f"{'До' if upper else 'Стоимость:'} {quote.reserve:g} 🍌",
        }
    except (ValueError, KeyError, TypeError):
        return None
    except Exception as exc:  # noqa: BLE001 - prevent launch without a displayed offer
        logger.warning("HappyWan Telegram estimate unavailable: error_type=%s", type(exc).__name__)
        return None


async def _happywan_internal_quote(actor_id, client_request_id, recipe):
    try:
        runtime = await _runtime()
        quote = await runtime.quote_telegram_wan3_prime(
            telegram_id=actor_id, client_request_id=client_request_id, recipe=recipe,
        )
        reserve = float(quote["reserve_cost"])
        if not math.isfinite(reserve) or reserve < 0 or (not quote.get("admin_free") and reserve <= 0):
            raise ValueError("Invalid quote amount")
        if quote.get("tariff_missing") or not quote.get("quote_hash"):
            raise ValueError("Missing quote")
        return quote, None
    except (ValueError, KeyError, TypeError, PermissionError, Wan3PrimeLifecycleError):
        return None, "Стоимость пока недоступна. Проверьте материалы и настройки."
    except Exception as exc:  # noqa: BLE001 - a quote cannot reserve funds
        logger.warning("HappyWan Telegram quote unavailable: error_type=%s", type(exc).__name__)
        return None, "Не удалось получить расчёт. Черновик сохранён, запуск не выполнен."


def _happywan_quote_label(quote):
    if quote.get("admin_free"):
        return "К списанию: 0 🍌"
    label = "Максимальный резерв" if quote.get("auto_duration") else "Стоимость"
    return f"{label}: {float(quote['reserve_cost']):g} 🍌"


_HAPPY_DEFINITIVE_REJECTIONS = {"stale_quote", "missing_quote", "insufficient_credits", "missing_rate"}


async def _happywan_launch_frozen(actor_id, client_request_id, idempotency_key, quote_hash, recipe):
    try:
        runtime = await _runtime()
        result = await runtime.launch_telegram_wan3_prime(
            telegram_id=actor_id, client_request_id=client_request_id, idempotency_key=idempotency_key,
            quote_hash=quote_hash, recipe=recipe,
        )
    except Wan3PrimeLifecycleError as exc:
        if exc.code == "idempotency_conflict":
            return {"status": "conflict", "notice": "Этот черновик уже связан с другой задачей. Создайте новый."}
        if exc.code in _HAPPY_DEFINITIVE_REJECTIONS:
            notice = ("Недостаточно бананов. Пополните баланс и нажмите «Создать видео»."
                      if exc.code == "insufficient_credits" else
                      "Расчёт обновился. Проверьте цену и нажмите «Создать видео».")
            return {"status": "rejected", "notice": notice}
        logger.warning("HappyWan Telegram acceptance unconfirmed: code=%s", exc.code)
        return {"status": "unknown"}
    except (Wan3PrimeValidationError, PermissionError):
        return {"status": "rejected", "notice": "Проверьте материалы и настройки. Запуск не выполнен."}
    except Exception as exc:  # noqa: BLE001 - ambiguous submissions keep their original idempotency key
        logger.warning("HappyWan Telegram acceptance unconfirmed: error_type=%s", type(exc).__name__)
        return {"status": "unknown"}
    return {"status": result.get("status") or "unknown", "task_id": result.get("internal_task_id")}


async def _happywan_submit_prompt(target, state, draft, actor_id):
    # Callers are a revision-bound callback or the committed text with its own quote.
    if not draft.get("quote_hash") or not draft.get("quoted_price"):
        await _happywan_show(target, state, draft, actor_id=actor_id)
        return
    draft["attempted"] = True
    await state.update_data(happywan_preview=draft)
    await _happywan_send_progress(target, price=draft["quoted_price"])
    outcome = await _happywan_launch_frozen(actor_id, draft["id"], draft["id"], draft["quote_hash"], draft["recipe"])
    draft["status"] = outcome["status"]
    draft["task_id"] = outcome.get("task_id")
    if outcome["status"] == "rejected":
        draft.update(attempted=False, quote_hash=None, prompt_locked=False, launch_notice=outcome["notice"])
    elif outcome.get("notice"):
        draft["launch_notice"] = outcome["notice"]
    await _happywan_show(target, state, draft, actor_id=actor_id)


async def _show_happywan_repeat_outcome(target, state, draft):
    record = draft.happywan_repeat_submission
    status = record["outcome"]["status"]
    unknown = status == "unknown"
    if unknown:
        label = "Отправка не подтверждена. Проверьте этот запуск."
        rows = [[("Проверить этот запуск", f"hw_repeat_recover:{_photo_choice_token(draft)}")]]
    else:
        label = {"accepted": "Видео принято в обработку", "queued": "Видео поставлено в очередь",
                 "done": "Видео готово", "failed": "Видео не создано",
                 "conflict": "Этот черновик уже использован. Создайте новый."}.get(status, "Запуск обработан")
        rows = [[("Новая задача", "wan3_new")]]
    await state.set_state(Wan3PrimeStates.reviewing)
    await state.update_data(**draft_to_state(draft))
    await target.answer(
        f"{label}\n{record['price_label']}" +
        (f"\nTask ID: {record['outcome']['task_id']}" if record["outcome"].get("task_id") else ""),
        reply_markup=_keyboard(rows), parse_mode=None,
    )


async def _submit_happywan_repeat(target, state, draft, actor_id):
    if not (draft.quote_hash and draft.last_quote
            and draft.quote_hash == draft.last_quote.get("quote_hash")):
        await _show_dashboard(target, state, draft, actor_id=actor_id, edit=False)
        return
    recipe = build_wan3_payload(draft)
    draft.happywan_repeat_submission = {
        "recipe": recipe, "quote_hash": draft.quote_hash,
        "price_label": _happywan_quote_label(draft.last_quote),
        "outcome": {"status": "unknown"},
    }
    await state.update_data(**draft_to_state(draft))
    await _happywan_send_progress(target)
    await _retry_happywan_repeat(target, state, draft, actor_id)


async def _retry_happywan_repeat(target, state, draft, actor_id):
    record = draft.happywan_repeat_submission
    outcome = await _happywan_launch_frozen(
        actor_id, draft.client_request_id, draft.idempotency_key, record["quote_hash"], record["recipe"],
    )
    if outcome["status"] == "rejected":
        draft.happywan_repeat_submission = None
        await _show_dashboard(target, state, draft, actor_id=actor_id, edit=False)
        await target.answer(outcome["notice"], parse_mode=None)
    else:
        record["outcome"] = outcome
        await _show_happywan_repeat_outcome(target, state, draft)


@router.callback_query(StateFilter(*Wan3PrimeStates.__all_states__), F.data.startswith(("hw_repeat_send:", "hw_repeat_recover:")))
@_serialized_draft_edit
async def submit_happywan_repeat_callback(callback: types.CallbackQuery, state: FSMContext):
    state_data = await state.get_data()
    draft = draft_from_state(state_data)
    action, _, token = str(callback.data).partition(":")
    expected = draft.happywan_repeat_revision if action == "hw_repeat_send" else _photo_choice_token(draft)
    if not draft.happywan_result_repeat or token != expected:
        await callback.answer("Экран устарел.", show_alert=True)
        return
    existing = draft.happywan_repeat_submission
    if action == "hw_repeat_recover" and existing and existing["outcome"]["status"] == "unknown":
        await callback.answer()
        await _retry_happywan_repeat(callback.message, state, draft, callback.from_user.id)
    elif (action == "hw_repeat_send" and not existing and await state.get_state() == Wan3PrimeStates.dashboard.state
          and not any(state_data.get(key) for key in ("wan3_uploading", "happywan_repeat_pending"))):
        await callback.answer()
        await _submit_happywan_repeat(callback.message, state, draft, callback.from_user.id)
    else:
        await callback.answer("Этот запрос уже отправлен или экран изменился.", show_alert=True)


async def _queue_happywan_repeat_prompt(message, state, draft, text):
    identity = prompt_message_identity(message)
    if identity is None or identity[0][0] != identity[0][1] or not _HAPPY_PROMPT_FRAGMENTS.claim(identity):
        return
    scope, message_id = identity
    data = await state.get_data()
    if message_id <= data.get("happywan_repeat_last_id", 0):
        return
    pending = data.get("happywan_repeat_pending")
    if pending and (pending["scope"] != list(scope) or not _HAPPY_PROMPT_FRAGMENTS.is_open(scope, pending["token"])):
        return
    if not pending:
        pending = {"scope": list(scope), "token": uuid.uuid4().hex}
        await state.update_data(happywan_repeat_pending=pending)
    entry_id = draft.client_request_id

    async def commit(target, combined, length, last_id):
        async with _actor_lock(message.from_user.id):
            current = await state.get_data()
            fresh = draft_from_state(current)
            active = (current.get("happywan_repeat_pending") or {}).get("token") == pending["token"]
            if (not active or fresh.client_request_id != entry_id or fresh.happywan_repeat_submission
                    or await state.get_state() not in {Wan3PrimeStates.waiting_prompt.state, Wan3PrimeStates.dashboard.state}):
                return
            await state.update_data(happywan_repeat_pending=None, happywan_repeat_last_id=last_id)
            if combined is None:
                await target.answer(f"Промпт слишком длинный ({length} символов). Запуск не выполнен.", parse_mode=None)
                return
            fresh.prompt = "" if combined.strip() == "-" else combined.strip()
            invalidate_quote(fresh)
            await state.update_data(**draft_to_state(fresh))
            await _show_dashboard(target, state, fresh, actor_id=message.from_user.id, edit=False)

    _HAPPY_PROMPT_FRAGMENTS.add(identity, pending["token"], message, text, commit)


async def _happywan_send_progress(target, *, price=None):
    text = "Настройки проверены. Отправляю видео в обработку…"
    if price:
        text = f"{price}\n{text}"
    try:
        await target.answer(text, parse_mode=None)
    except Exception as exc:  # noqa: BLE001 - response delivery must not change the frozen request
        logger.info("HappyWan Telegram progress message failed: error_type=%s", type(exc).__name__)


def _happywan_can_submit_empty(draft):
    recipe = draft["recipe"]
    if recipe["prompt"] or any(draft.get(key) for key in ("input_kind", "prompt_invalid", "prompt_pending")):
        return False
    if recipe["scenario"] == "frames":
        return bool(recipe["first_frame_url"])
    return recipe["scenario"] == "reference" and any(
        recipe[field] for field in ("reference_image_urls", "reference_video_urls", "reference_audio_urls")
    )


def _happywan_can_submit_prompt(draft):
    return bool(draft["recipe"]["prompt"].strip()) and not any(
        draft.get(key) for key in ("attempted", "input_kind", "prompt_invalid", "prompt_pending")
    )


def _happywan_prompt_can_autostart(draft):
    if not draft.get("auto_prompt") or not _happywan_can_submit_prompt(draft):
        return False
    recipe = draft["recipe"]
    if recipe["model"] != "happywan":
        return False
    mode = recipe["scenario"]
    if mode == "reference":
        return any(recipe[field] for field in _HAPPY_RESULT_MEDIA)
    if mode == "frames":
        return bool(recipe["first_frame_url"])
    if mode in {"edit", "extend"}:
        return bool(recipe["reference_video_urls"])
    return mode == "text"


def _happywan_actions(draft):
    recipe = draft["recipe"]
    mode = recipe["scenario"]
    prefix = f'hw:{draft["revision"]}:'

    def row(*items):
        return [(label, prefix + action) for label, action in items]

    if draft["attempted"]:
        if draft["status"] in {None, "unknown"}:
            return _keyboard([row(("Проверить этот запуск", "launch"))])
        return _keyboard([row(("Новая генерация", "new")), [("🔙 К моделям", "video_change_model")]])
    if draft.get("input_kind") == "duration" and mode != "edit":
        return _keyboard([
            *_happywan_time_rows(recipe["duration"], prefix + "seconds:"),
            row(("✓ Auto" if recipe["duration"] == -1 else "Auto", "auto")),
            row(("↩️ Назад без изменений", "duration_back")),
        ])
    rows = []
    if not draft.get("auto_prompt"):
        rows.append(row(("✏️ Описать видео (промпт)", "prompt")))
    elif draft.get("prompt_locked") or draft.get("prompt_invalid"):
        rows.append(row(("✏️ Изменить описание", "prompt")))
    if mode == "reference":
        rows.append(row(("📷 Добавить фото-референсы", "media:image")))
    elif mode == "frames":
        rows.append(row(("Первый кадр", "media:first"), ("Последний кадр", "media:last")))
    elif mode in {"edit", "extend"}:
        rows.append(row(("📎 Исходное видео", "media:video")))
    if draft["pro"]:
        rows.extend(row(*[(label, "mode:" + key) for key, label in list(_HAPPY_MODES.items())[i:i+2]])
                    for i in range(0, len(_HAPPY_MODES), 2))
        if mode in {"reference", "edit", "extend"}:
            if mode != "reference":
                rows.append(row(("📷 Фото-референсы", "media:image")))
            if mode == "reference":
                rows.append(row(("📎 Видео-референс (исходник)", "media:video")))
            rows.append(row(("🎵 Аудио-референс (исходник)", "media:audio")))
    if any(recipe.get(field) for field in _HAPPY_FIELDS.values()):
        rows.append(row(("Удалить материалы", "clear")))
    rows.append(row(*[(quality, "quality:" + quality) for quality in RESOLUTIONS]))
    if mode != "edit":
        seconds = recipe["duration"]
        selected = "Auto" if seconds == -1 else f"{seconds} с"
        rows.append(row((f"⏱ Длительность · {selected}", "duration"), ("Auto", "auto")))
    rows.append(row(("🔊 Звук результата: вкл" if recipe["audio"] else "🔇 Звук результата: выкл", "audio")))
    if draft["pro"] and mode not in {"edit", "extend"}:
        ratios = (*RATIOS, "21:9")
        rows.extend(row(*[(ratio, "ratio:" + ratio) for ratio in ratios[i:i+3]])
                    for i in range(0, len(ratios), 3))
    rows.append(row(("⚙️ Свернуть дополнительные настройки" if draft["pro"] else "⚙️ Дополнительные настройки · PRO", "pro")))
    if draft.get("quote_hash") and _happywan_can_submit_prompt(draft):
        rows.append(row(("▶️ Создать видео", "submit")))
    elif draft.get("quote_hash") and _happywan_can_submit_empty(draft):
        rows.append(row(("▶️ Создать видео", "submit_empty")))
    rows.append([("🔙 К моделям", "video_change_model")])
    return _keyboard(rows)


def _happywan_text(draft):
    recipe = draft["recipe"]
    label = "HappyWan Prime" if recipe["model"] == "happywan_prime" else "HappyWan"
    if draft.get("input_kind") == "duration":
        return _happywan_time_text(recipe["duration"])
    duration = "Auto" if recipe["duration"] == -1 else str(recipe["duration"]) + " с"
    if recipe["scenario"] == "edit":
        duration = "длительность исходного видео"
    mode = recipe["scenario"]
    ratio = "Автоформат" if recipe["aspect_ratio"] == "adaptive" else recipe["aspect_ratio"]
    lines = [
        f"🎬 {label} — создание видео",
        "Режим: автоматически по фото-референсам" if mode == "reference" else f"Режим: {_HAPPY_MODES[mode]}",
        f"{recipe['resolution']} · {ratio} · {duration}",
        "",
    ]
    if mode == "reference":
        lines.extend([
            "Сначала отправьте материалы, затем описание." if draft.get("auto_prompt")
            else "Отправьте описание и материалы в любом порядке.",
            "После отправки описания бот рассчитает цену и запустит видео."
            if draft.get("auto_prompt") else "Проверьте цену и нажмите «Создать видео».",
            "",
        ])
    elif mode == "frames":
        lines.append("Добавьте первый и при необходимости последний кадр.")
    elif mode in {"edit", "extend"}:
        lines.append("Добавьте исходное видео, которое нужно изменить или продолжить.")
    else:
        lines.append("Опишите словами, какое видео создать.")
    if mode in {"reference", "edit", "extend"}:
        lines.append(f"📷 Фото-референсы: {len(recipe['reference_image_urls'])}/50")
        if draft["pro"] or recipe["reference_video_urls"] or recipe["reference_audio_urls"]:
            lines.append(f"Доп. референсы: видео — {len(recipe['reference_video_urls'])}, аудио — {len(recipe['reference_audio_urls'])}")
    elif mode == "frames":
        lines.append(f"Кадры: {'✓' if recipe['first_frame_url'] else '—'} / {'✓' if recipe['last_frame_url'] else '—'}")
    if mode != "reference":
        lines.append("Отправьте описание для автоматического запуска." if draft.get("auto_prompt")
                     else "Запуск только по кнопке «Создать видео».")
    if _happywan_can_submit_prompt(draft):
        lines.append("Описание сохранено. Если автозапуск не состоялся, проверьте материалы "
                     "и нажмите «Создать видео», когда появится цена." if draft.get("auto_prompt")
                     else "Описание сохранено. Можно добавить материалы перед запуском.")
    lines.append(draft.get("quoted_price") or draft.get("quote_notice") or "Стоимость появится после заполнения настроек.")
    if draft.get("launch_notice"):
        lines.append(draft["launch_notice"])
    lines.append("✏️ Промпт: " + (recipe["prompt"][:350] or "не задан"))
    if draft.get("prompt_invalid"):
        lines.append("Промпт не обновлён. Выберите редактирование описания и пришлите сокращённый текст.")
    if draft.get("input_kind"):
        lines.append("Отправьте: " + {
            "prompt": "текст инструкции. Если Telegram разделит его, отправьте части подряд",
            "image": "фото-референсы или ссылку на изображение",
            "video": "исходное видео или ссылку на него (не готовый результат)",
            "audio": "исходное аудио или ссылку на него",
            "first": "первый кадр", "last": "последний кадр",
        }[draft["input_kind"]])
    elif mode == "reference" and not draft["pro"]:
        lines.append("Видео- и аудио-референсы — в дополнительных настройках.")
    if draft["attempted"]:
        status = draft.get("status")
        labels = {"accepted": "Видео принято в обработку", "queued": "Видео поставлено в очередь",
                  "done": "Видео готово", "failed": "Видео не создано",
                  "conflict": "Этот черновик уже использован"}
        lines.append(labels.get(status, "Статус отправки не подтверждён. Проверьте этот запуск."))
        if draft.get("task_id"):
            lines.append("Задача: " + str(draft["task_id"]))
    return "\n".join(lines)


async def _happywan_show(target, state, draft, *, edit=False, actor_id=None, prompt_committed=False):
    from aiogram.exceptions import TelegramBadRequest

    # Rotate callback version on every render: stale confirmations cannot launch a new draft.
    draft["revision"] = uuid.uuid4().hex[:12]
    if not draft.get("attempted"):
        draft.update(quote_hash=None, quoted_price=None, quote_notice=None)
        if actor_id and (_happywan_can_submit_prompt(draft) or _happywan_can_submit_empty(draft)):
            entry = await state.get_data()
            entry_state = await state.get_state()
            quote, draft["quote_notice"] = await _happywan_internal_quote(actor_id, draft["id"], draft["recipe"])
            current = await state.get_data()
            if (await state.get_state() != entry_state
                    or (current.get("happywan_preview") or {}).get("id") != (entry.get("happywan_preview") or {}).get("id")
                    or current.get("v_model") != entry.get("v_model")):
                return
            if quote:
                draft.update(quote_hash=quote["quote_hash"], quoted_price=_happywan_quote_label(quote))
    await state.set_state(HappyWanPreviewStates.editing)
    await state.update_data(happywan_preview=draft, v_model=draft["recipe"]["model"])
    if (prompt_committed and actor_id and draft.get("quote_hash")
            and _happywan_prompt_can_autostart(draft)
            and _happywan_available(draft["recipe"]["model"], actor_id)):
        await _happywan_submit_prompt(target, state, draft, actor_id)
        return
    kwargs = {"reply_markup": _happywan_actions(draft), "parse_mode": None}
    if edit:
        try:
            await target.edit_text(_happywan_text(draft), **kwargs)
            return
        except TelegramBadRequest:
            pass
    await target.answer(_happywan_text(draft), **kwargs)


@router.callback_query(F.data.startswith("happywan_open:"))
async def open_happywan_preview(callback: types.CallbackQuery, state: FSMContext):
    from bot.services.happywan_settings import MODEL_KEYS

    model = str(callback.data).split(":", 1)[1]
    if model not in MODEL_KEYS or not _happywan_available(model, callback.from_user.id):
        await callback.answer("Модель недоступна", show_alert=True)
        return
    async with _actor_lock(callback.from_user.id):
        previous = (await state.get_data()).get("happywan_preview") or {}
        if previous.get("attempted") and previous.get("status") in {None, "unknown"}:
            await _happywan_show(callback.message, state, previous, edit=True, actor_id=callback.from_user.id)
        else:
            await _happywan_show(callback.message, state, _happywan_new(model), edit=True, actor_id=callback.from_user.id)
    await callback.answer()


def _happywan_media_allowed(recipe, kind):
    mode = recipe["scenario"]
    if mode == "frames":
        return kind in {"first", "last"}
    return mode in {"reference", "edit", "extend"} and kind in {"image", "video", "audio"}


def _happywan_change_mode(draft, mode):
    recipe = draft["recipe"]
    if mode == recipe["scenario"]:
        return
    for media_field in _HAPPY_FIELDS.values():
        recipe[media_field] = None if media_field.endswith("_url") else []
    recipe["scenario"] = mode
    if mode in {"edit", "extend"}:
        recipe["aspect_ratio"] = "adaptive"
    if mode == "edit":
        recipe["duration"] = -1
    draft["media_order"] = {}
    draft["input_kind"] = None


@router.callback_query(StateFilter(HappyWanPreviewStates.editing), F.data.startswith("hw:"))
async def happywan_preview_action(callback: types.CallbackQuery, state: FSMContext):
    _, revision, action = str(callback.data).split(":", 2)
    async with _actor_lock(callback.from_user.id):
        data = await state.get_data()
        draft = deepcopy(data.get("happywan_preview") or {})
        if await state.get_state() != HappyWanPreviewStates.editing.state or draft.get("revision") != revision:
            await callback.answer("Экран устарел. Используйте последнее сообщение.", show_alert=True)
            return
        recipe = draft["recipe"]
        attempted = draft["attempted"]
        if not _happywan_available(recipe["model"], callback.from_user.id) and not (attempted and action == "launch"):
            await callback.answer("Модель недоступна", show_alert=True)
            return
        if attempted and action not in {"launch", "new"}:
            await callback.answer("Сначала проверьте текущий запуск.", show_alert=True)
            return
        pending = draft.get("prompt_pending")
        if pending and action != "prompt":
            await callback.answer("Дождитесь, пока соберу части промпта.", show_alert=True)
            return
        if draft.get("input_kind") == "prompt" and action in {"quote", "launch", "submit"}:
            await callback.answer("Сначала отправьте новый промпт.", show_alert=True)
            return
        if draft.get("prompt_invalid") and action in {"quote", "launch", "submit", "submit_empty"}:
            await callback.answer("Сначала замените слишком длинный промпт.", show_alert=True)
            return
        try:
            if action == "new":
                if not attempted or draft["status"] in {None, "unknown"}:
                    raise ValueError("Сначала подтвердите статус текущей задачи.")
                draft = _happywan_new(recipe["model"])
            elif action == "launch":
                if not attempted or not draft["quote_hash"] or draft["status"] not in {None, "unknown"}:
                    raise ValueError("Этот запуск не ожидает подтверждения статуса.")
                outcome = await _happywan_launch_frozen(callback.from_user.id, draft["id"], draft["id"], draft["quote_hash"], recipe)
                draft["status"] = outcome["status"]
                draft["task_id"] = outcome.get("task_id")
                if outcome["status"] == "rejected":
                    draft.update(attempted=False, quote_hash=None, prompt_locked=False, launch_notice=outcome["notice"])
            elif action == "submit":
                if not _happywan_can_submit_prompt(draft):
                    raise ValueError("Проверьте материалы и описание.")
                await callback.answer()
                await _happywan_submit_prompt(callback.message, state, draft, callback.from_user.id)
                return
            elif action == "submit_empty":
                if not _happywan_can_submit_empty(draft):
                    raise ValueError("Проверьте материалы и описание.")
                await callback.answer()
                await _happywan_submit_prompt(callback.message, state, draft, callback.from_user.id)
                return
            elif action == "quote":
                await callback.answer("Стоимость считается автоматически. Используйте кнопку «Создать видео».", show_alert=True)
                return
            else:
                draft["quote_hash"] = None
                draft["input_kind"] = None
                draft.pop("launch_notice", None)
                if action == "pro":
                    draft["pro"] = not draft["pro"]
                elif action == "prompt":
                    if pending:
                        _HAPPY_PROMPT_FRAGMENTS.cancel(tuple(pending["scope"]), pending["token"])
                    draft.pop("prompt_pending", None)
                    draft["prompt_locked"] = False
                    draft["input_kind"] = "prompt"
                elif action == "duration" and recipe["scenario"] != "edit":
                    draft["input_kind"] = "duration"
                elif action == "duration_back" and recipe["scenario"] != "edit":
                    draft["input_kind"] = None
                elif action.startswith("seconds:") and recipe["scenario"] != "edit":
                    seconds = int(action.split(":", 1)[1])
                    if seconds not in HAPPYWAN_SECONDS:
                        raise ValueError("Недопустимая длительность")
                    recipe["duration"] = seconds
                elif action == "auto" and recipe["scenario"] != "edit":
                    recipe["duration"] = -1
                elif action == "audio":
                    recipe["audio"] = not recipe["audio"]
                elif action == "clear":
                    for media_field in _HAPPY_FIELDS.values():
                        recipe[media_field] = None if media_field.endswith("_url") else []
                    draft["media_order"] = {}
                elif action.startswith("media:") and _happywan_media_allowed(recipe, action.split(":", 1)[1]):
                    selected_kind = action.split(":", 1)[1]
                    if not draft["pro"] and (selected_kind == "audio" or (selected_kind == "video" and recipe["scenario"] == "reference")):
                        raise ValueError("Видео- и аудио-референсы находятся в дополнительных настройках.")
                    draft["input_kind"] = selected_kind
                elif draft["pro"] and action.startswith("mode:") and action.split(":", 1)[1] in _HAPPY_MODES:
                    _happywan_change_mode(draft, action.split(":", 1)[1])
                elif action.startswith("quality:") and action.split(":", 1)[1] in RESOLUTIONS:
                    recipe["resolution"] = action.split(":", 1)[1]
                elif (action.startswith("ratio:") and action.split(":", 1)[1] in (*RATIOS, "21:9")
                      and recipe["scenario"] not in {"edit", "extend"}):
                    recipe["aspect_ratio"] = action.split(":", 1)[1]
                else:
                    raise ValueError("Настройка недоступна.")
        except Wan3PrimeLifecycleError as exc:
            if action == "launch" and exc.code in {"stale_quote", "missing_quote", "insufficient_credits", "missing_rate"}:
                draft["attempted"] = False
                draft["quote_hash"] = None
                await _happywan_show(callback.message, state, draft, edit=True, actor_id=callback.from_user.id)
            await callback.answer("Не удалось подтвердить операцию. Проверьте настройки или повторите этот запуск.", show_alert=True)
            return
        except (ValueError, PermissionError) as exc:
            if action == "launch" and isinstance(exc, Wan3PrimeValidationError):
                draft["attempted"] = False
                draft["quote_hash"] = None
                await _happywan_show(callback.message, state, draft, edit=True, actor_id=callback.from_user.id)
            logger.info("HappyWan Telegram rejected: action=%s type=%s", action.split(":")[0], type(exc).__name__)
            await callback.answer("Проверьте материалы и настройки. Запуск не подтверждён.", show_alert=True)
            return
        except Exception as exc:  # noqa: BLE001 - ambiguous submissions retain the frozen idempotency key
            logger.warning("HappyWan Telegram deferred: action=%s type=%s", action.split(":")[0], type(exc).__name__)
            await callback.answer("Операция не подтверждена. Используйте тот же запрос.", show_alert=True)
            return
        await _happywan_show(callback.message, state, draft, edit=True, actor_id=callback.from_user.id)
    await callback.answer()


async def _queue_happywan_prompt(message, state, draft, text: str) -> bool:
    """Buffer text before changing the draft; caller holds this actor's lock."""
    identity = prompt_message_identity(message)
    if identity is None:
        return False
    scope, message_id = identity
    previous = draft.get("prompt_last_message") or {}
    last_seen = (await state.get_data()).get("happywan_preview_last_prompt") or {}
    if any(item.get("scope") == list(scope) and message_id <= item.get("id", 0)
           for item in (previous, last_seen)):
        return True
    if not _HAPPY_PROMPT_FRAGMENTS.claim(identity):
        return True
    pending = draft.get("prompt_pending")
    if pending and (
        pending["scope"] != list(scope)
        or not _HAPPY_PROMPT_FRAGMENTS.is_open(scope, pending["token"])
    ):
        await message.answer("Промпт уже собирается. Для нового текста выберите редактирование описания.", parse_mode=None)
        return True
    if not pending and draft.get("prompt_locked") and draft.get("input_kind") != "prompt":
        await message.answer("Промпт уже собран. Чтобы заменить его, выберите редактирование описания.", parse_mode=None)
        return True
    if pending is None:
        pending = {"scope": list(scope), "token": uuid.uuid4().hex}
        draft["prompt_pending"] = pending
        draft["quote_hash"] = None
        await state.update_data(happywan_preview=draft)

    entry_id, token = draft["id"], pending["token"]

    async def commit(target, combined, length, last_id):
        async with _actor_lock(message.from_user.id):
            current = deepcopy((await state.get_data()).get("happywan_preview") or {})
            stored = current.get("prompt_pending") or {}
            if (
                await state.get_state() != HappyWanPreviewStates.editing.state
                or current.get("id") != entry_id
                or stored.get("token") != token
                or current.get("attempted")
            ):
                return
            current.pop("prompt_pending", None)
            current["prompt_last_message"] = {"scope": list(scope), "id": last_id}
            await state.update_data(happywan_preview_last_prompt=current["prompt_last_message"])
            current["prompt_locked"] = True
            current["input_kind"] = None
            current["quote_hash"] = None
            current["prompt_invalid"] = combined is None
            if combined is None:
                await state.update_data(happywan_preview=current)
                await target.answer(
                    (f"Промпт слишком длинный: {length:,} символов. Максимум — "
                     f"{HAPPYWAN_MAX_PROMPT_LENGTH:,}. Текст не обрезан; расчёт и запуск не выполнены.")
                    .replace(",", " "),
                    parse_mode=None,
                )
                return
            current["recipe"]["prompt"] = "" if combined.strip() == "-" else combined.strip()
            # A limit-sized tail may still be waiting for another Telegram message.
            # Keep its quote/manual fallback rather than committing a paid partial job.
            full_text = len(str(getattr(target, "text", "") or "")) < PROMPT_FRAGMENT_LONG_THRESHOLD
            await _happywan_show(target, state, current, actor_id=message.from_user.id,
                                 prompt_committed=full_text)

    _HAPPY_PROMPT_FRAGMENTS.add(identity, token, message, text, commit)
    return True


@router.message(StateFilter(HappyWanPreviewStates.editing),
                F.photo | F.video | F.document | F.audio | F.voice | (F.text & ~F.text.startswith("/")))
async def receive_happywan_preview(message: types.Message, state: FSMContext):
    entry_id = ((await state.get_data()).get("happywan_preview") or {}).get("id")
    async with _actor_lock(message.from_user.id):
        draft = deepcopy((await state.get_data()).get("happywan_preview") or {})
        if await state.get_state() != HappyWanPreviewStates.editing.state or draft.get("id") != entry_id or not draft:
            return
        if draft["attempted"]:
            identity = prompt_message_identity(message)
            previous = (await state.get_data()).get("happywan_preview_last_prompt") or {}
            if identity and previous.get("scope") == list(identity[0]) and identity[1] <= previous.get("id", 0):
                return
            await message.answer("Видео уже отправлено. Для нового промпта создайте новую генерацию.", parse_mode=None)
            return
        recipe = draft["recipe"]
        if not _happywan_available(recipe["model"], message.from_user.id):
            await message.answer("Модель недоступна.", parse_mode=None)
            return
        raw_text = str(getattr(message, "text", "") or "")
        text = raw_text.strip()
        kind = draft.get("input_kind")
        if text.startswith("/"):
            return
        is_media = bool(_message_file(message)) or (_looks_url(text) and kind != "prompt")
        if text and not is_media and kind in {None, "prompt"}:
            identity = prompt_message_identity(message)
            if identity is not None and identity[0][0] == identity[0][1]:
                await _queue_happywan_prompt(message, state, draft, raw_text)
            return
        try:
            if kind == "duration":
                if not re.fullmatch(r"\d+", text) or int(text) not in HAPPYWAN_SECONDS or recipe["scenario"] == "edit":
                    raise ValueError(f"Длительность: целое число {HAPPYWAN_SECONDS[0]}–{HAPPYWAN_SECONDS[-1]} секунд.")
                recipe["duration"] = int(text)
            elif is_media:
                if kind not in _HAPPY_FIELDS:
                    if _looks_url(text):
                        if recipe["scenario"] == "reference":
                            kind = "image"
                        else:
                            raise ValueError("Выберите тип материала перед отправкой ссылки.")
                    else:
                        kind = _detected_input_kind(message)
                if recipe["scenario"] == "reference" and not draft["pro"] and kind in {"video", "audio"}:
                    raise ValueError("Для создания видео просто отправьте фото. Чтобы добавить исходное видео или аудио, откройте «Дополнительные настройки».")
                if not _happywan_media_allowed(recipe, kind):
                    raise ValueError("Этот материал не поддерживается выбранным режимом.")
                field = _HAPPY_FIELDS[kind]
                limit = {"image": 50, "video": 1 if recipe["scenario"] in {"edit", "extend"} else 10, "audio": 10}.get(kind, 1)
                if field.endswith("_urls") and len(recipe[field]) >= limit:
                    raise ValueError(f"Достигнут лимит {limit}. Удалите материалы перед добавлением.")
                url = await _store_or_import_media(message, Wan3PrimeDraft(), kind)
                latest = (await state.get_data()).get("happywan_preview") or {}
                if await state.get_state() != HappyWanPreviewStates.editing.state or latest.get("id") != entry_id:
                    return
                if field.endswith("_urls"):
                    if url not in recipe[field]:
                        recipe[field].append(url)
                    draft["media_order"][url] = getattr(message, "message_id", 0) or 0
                    recipe[field].sort(key=lambda value: draft["media_order"].get(value, 0))
                else:
                    recipe[field] = url
                caption = str(getattr(message, "caption", "") or "").strip()
                if caption and len(caption) <= HAPPYWAN_MAX_PROMPT_LENGTH and not draft.get("prompt_locked") and not draft.get("prompt_pending"):
                    recipe["prompt"] = caption
                    draft["prompt_invalid"] = False
            else:
                if not text or len(text) > HAPPYWAN_MAX_PROMPT_LENGTH:
                    raise ValueError("Введите промпт до 20 000 символов.")
                recipe["prompt"] = "" if text == "-" else text
                draft["prompt_invalid"] = False
        except ValueError as exc:
            await message.answer(str(exc), parse_mode=None)
            return
        except Exception as exc:  # noqa: BLE001 - preserve draft on storage failure
            logger.warning("HappyWan Telegram upload failed: type=%s", type(exc).__name__)
            await message.answer("Не удалось сохранить материал. Черновик сохранён.", parse_mode=None)
            return
        draft["quote_hash"] = None
        draft["input_kind"] = None
        await _happywan_show(message, state, draft, actor_id=message.from_user.id)
