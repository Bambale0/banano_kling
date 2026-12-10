"""Direct inline cross-chat choice, with no global settings management."""

import re

from aiogram import Router
from aiogram.types import InlineKeyboardButton, SwitchInlineQueryChosenChat

from bot.services.telegram_photo_share import cached_photo_result, peek_photo_intent

_QUERY = re.compile(r"sharephoto ([a-f0-9]{32})")


def direct_share_button(token: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(
        text="Выбрать чат или канал",
        switch_inline_query_chosen_chat=SwitchInlineQueryChosenChat(
            query=f"sharephoto {token}", allow_user_chats=True,
            allow_group_chats=True, allow_channel_chats=True,
        ),
    )


async def answer_direct_photo_share(query) -> None:
    results = []
    matched = _QUERY.fullmatch(query.query or "")
    if matched:
        intent = await peek_photo_intent(query.from_user.id, matched.group(1))
        if intent:
            results = [await cached_photo_result(query.bot, intent)]
    await query.answer(results=results, is_personal=True, cache_time=0)


router = Router(name="telegram_direct_photo_share")
router.inline_query.register(answer_direct_photo_share)
