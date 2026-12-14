"""Durable, owner-issued capabilities for repeating a photo outside the feed."""

import hashlib
import re
from dataclasses import dataclass
from uuid import uuid4

from bot import db

START_PREFIX = "sharedphoto_"
TOKEN_RE = re.compile(r"[a-f0-9]{32}")
UNAVAILABLE = "Эта ссылка на повтор больше не действует. Попросите автора поделиться работой заново."

_LINK_TABLE = """
CREATE TABLE IF NOT EXISTS telegram_photo_repeat_links (
    token_digest TEXT PRIMARY KEY NOT NULL,
    generation_id BIGINT NOT NULL REFERENCES generation_tasks(id) ON DELETE CASCADE,
    owner_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE
)
"""


async def init_photo_repeat_links(conn) -> None:
    # PostgreSQL's SQLite compatibility adapter skips DDL submitted via execute().
    ddl = conn.execute_native_ddl if db.is_postgres() else conn.execute
    await ddl(_LINK_TABLE)
    await ddl("CREATE INDEX IF NOT EXISTS idx_photo_repeat_generation ON telegram_photo_repeat_links(generation_id)")
    await ddl("CREATE INDEX IF NOT EXISTS idx_photo_repeat_owner ON telegram_photo_repeat_links(owner_id)")


def _token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


@dataclass(frozen=True)
class PhotoRepeatLink:
    generation_id: int
    task_id: str
    owner_id: int
    referral_code: str | None


async def issue_photo_repeat_link(generation_id: int, owner_id: int) -> str | None:
    token = uuid4().hex
    async with db.connect() as conn:
        cursor = await conn.execute(
            """
            INSERT INTO telegram_photo_repeat_links (token_digest, generation_id, owner_id)
            SELECT ?, id, user_id FROM generation_tasks
            WHERE id = ? AND user_id = ? AND type = 'image' AND status = 'completed'
              AND COALESCE(result_url, '') <> '' AND NOT COALESCE(is_adult_content, FALSE)
            RETURNING generation_id
            """,
            (_token_digest(token), generation_id, owner_id),
        )
        created = await cursor.fetchone()
        await conn.commit()
    return token if created else None


async def resolve_photo_repeat_link(token: str) -> PhotoRepeatLink | None:
    if not TOKEN_RE.fullmatch(token):
        return None
    async with db.connect() as conn:
        cursor = await conn.execute(
            """
            SELECT g.id, g.task_id, g.user_id, u.referral_code
            FROM telegram_photo_repeat_links l
            JOIN generation_tasks g ON g.id = l.generation_id AND g.user_id = l.owner_id
            JOIN users u ON u.id = l.owner_id
            WHERE l.token_digest = ? AND g.type = 'image' AND g.status = 'completed'
              AND COALESCE(g.result_url, '') <> '' AND NOT COALESCE(g.is_adult_content, FALSE)
            """,
            (_token_digest(token),),
        )
        row = await cursor.fetchone()
    if not row:
        return None
    code = str(row[3] or "").strip().upper()
    return PhotoRepeatLink(row[0], row[1], row[2], code if re.fullmatch(r"[A-Z0-9_-]{1,32}", code) else None)


async def revoke_photo_repeat_link(token: str, owner_telegram_id: int) -> bool:
    if not TOKEN_RE.fullmatch(token):
        return False
    async with db.connect() as conn:
        cursor = await conn.execute(
            """
            DELETE FROM telegram_photo_repeat_links
            WHERE token_digest = ? AND owner_id = (SELECT id FROM users WHERE telegram_id = ?)
            RETURNING generation_id
            """,
            (_token_digest(token), owner_telegram_id),
        )
        deleted = await cursor.fetchone()
        await conn.commit()
    return bool(deleted)
