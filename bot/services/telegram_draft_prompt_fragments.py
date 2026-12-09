"""Bounded assembly of Telegram fragments for an explicit draft, not submission."""
from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from bot.services.prompt_fragment_coalescer import (
    PROMPT_FRAGMENT_LONG_QUIET_SECONDS,
    PROMPT_FRAGMENT_LONG_THRESHOLD,
    PROMPT_FRAGMENT_QUIET_SECONDS,
)

logger = logging.getLogger(__name__)
Scope = tuple[int, int, int, int]
Completion = Callable[[Any, str | None, int, int], Awaitable[None]]


def prompt_message_identity(message: Any) -> tuple[Scope, int] | None:
    chat = getattr(getattr(message, "chat", None), "id", None)
    user = getattr(getattr(message, "from_user", None), "id", None)
    message_id = getattr(message, "message_id", None)
    if not all(type(value) is int for value in (chat, user, message_id)) or message_id <= 0:
        return None
    thread = getattr(message, "message_thread_id", None) or 0
    direct_topic = getattr(getattr(message, "direct_messages_topic", None), "topic_id", None) or 0
    return (chat, user, thread, direct_topic), message_id


@dataclass
class _DraftEntry:
    started: float
    parts: dict[int, tuple[Any, str]] = field(default_factory=dict)
    total: int = 0
    longest: int = 0
    timer: asyncio.Task | None = None


class TelegramDraftPromptFragments:
    """Collect at most one bounded input window for a chat/user/topic/entry."""

    def __init__(
        self,
        *,
        limit: int,
        quiet: float = PROMPT_FRAGMENT_QUIET_SECONDS,
        long_quiet: float = PROMPT_FRAGMENT_LONG_QUIET_SECONDS,
        window: float = 6.0,
    ) -> None:
        self.limit = limit
        self.quiet = quiet
        self.long_quiet = long_quiet
        self.window = max(window, long_quiet)
        self._active: dict[tuple[Scope, str], _DraftEntry] = {}
        self._seen: OrderedDict[tuple[Scope, int], None] = OrderedDict()

    def claim(self, identity: tuple[Scope, int]) -> bool:
        if identity in self._seen:
            return False
        self._seen[identity] = None
        if len(self._seen) > 4096:
            self._seen.popitem(last=False)
        return True

    def is_open(self, scope: Scope, token: str) -> bool:
        return (scope, token) in self._active

    def cancel(self, scope: Scope, token: str) -> None:
        entry = self._active.pop((scope, token), None)
        if entry is not None and entry.timer is not None:
            entry.timer.cancel()

    def add(
        self,
        identity: tuple[Scope, int],
        token: str,
        message: Any,
        text: str,
        complete: Completion,
    ) -> None:
        scope, message_id = identity
        key = scope, token
        now = asyncio.get_running_loop().time()
        entry = self._active.setdefault(key, _DraftEntry(now))
        if message_id in entry.parts:
            return
        entry.total += len(text) + bool(entry.parts)
        entry.longest = max(entry.longest, len(text))
        # Never pass a cut-off prompt downstream. After overflow retain only
        # message identities and the count until the window closes.
        entry.parts[message_id] = (message, text if entry.total <= self.limit else "")
        if entry.timer is not None:
            entry.timer.cancel()
        dwell = self.long_quiet if entry.longest >= PROMPT_FRAGMENT_LONG_THRESHOLD else self.quiet
        delay = max(0.0, min(dwell, entry.started + self.window - now))
        entry.timer = asyncio.create_task(self._finish(key, entry, delay, complete))

    async def _finish(
        self, key: tuple[Scope, str], entry: _DraftEntry, delay: float, complete: Completion
    ) -> None:
        try:
            await asyncio.sleep(delay)
            if self._active.get(key) is not entry:
                return
            self._active.pop(key)
            last_id = max(entry.parts)
            target = entry.parts[last_id][0]
            text = (
                "\n".join(entry.parts[mid][1] for mid in sorted(entry.parts))
                if entry.total <= self.limit else None
            )
            await complete(target, text, entry.total, last_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Telegram draft prompt processing failed")
