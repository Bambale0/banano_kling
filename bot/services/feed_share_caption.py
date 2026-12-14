"""Runtime text for public feed shares."""
from bot import database

SETTING_KEY = "feed_share_caption"
MAX_CAPTION = 500
DEFAULT_CAPTION = (
    "🔖 ПОВТОРИ\n\n"
    "Понравился образ? Создай свой вариант!\n\n"
    "1. Нажми «Повторить».\n"
    "2. Добавь своё фото или оставь без референса.\n"
    "3. Проверь настройки и запусти генерацию."
)


def validate_share_caption(value: str) -> str:
    text = value.strip()
    if not text or len(text.encode("utf-16-le")) // 2 > MAX_CAPTION:
        raise ValueError(f"Введите текст длиной от 1 до {MAX_CAPTION} символов.")
    return text


async def get_share_caption() -> str:
    value = await database.get_bot_setting(SETTING_KEY, DEFAULT_CAPTION)
    try:
        return validate_share_caption(value or "")
    except ValueError:
        return DEFAULT_CAPTION


async def save_share_caption(value: str, actor_id: int) -> bool:
    return await database.set_bot_setting(
        SETTING_KEY, validate_share_caption(value), updated_by_telegram_id=actor_id,
    )
