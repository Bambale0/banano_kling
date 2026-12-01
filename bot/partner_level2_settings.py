"""Audited second-line rates for a recipient or one specific referral branch.

The recipient/branch pair prevents a branch override from moving to another
recipient after reattachment. Null means inherited; zero is a real rate.
An invoice freezes all active overrides to preserve late referral attachment.
"""
from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

from bot import db as db_backend
from bot.config import config
from bot.partner_commission_settings import (
    PartnerCommissionConflict,
    PartnerCommissionError,
    _basis_points,
    _telegram_id,
)

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS partner_l2_commission_settings (
        recipient_telegram_id BIGINT NOT NULL REFERENCES users(telegram_id),
        branch_telegram_id BIGINT NOT NULL DEFAULT 0 CHECK(branch_telegram_id >= 0),
        basis_points INTEGER CHECK(basis_points >= 0 AND basis_points <= 10000 AND basis_points = CAST(basis_points AS INTEGER)),
        revision BIGINT NOT NULL CHECK(revision > 0),
        updated_by_telegram_id BIGINT NOT NULL,
        updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(recipient_telegram_id, branch_telegram_id)
    )""",
    """CREATE TABLE IF NOT EXISTS partner_l2_payment_terms (
        order_id TEXT PRIMARY KEY REFERENCES partner_payment_terms(order_id),
        overrides_json TEXT NOT NULL
    )""",
)


async def ensure_level2_schema(db: Any) -> None:
    execute = getattr(db, "execute_native_ddl", db.execute)
    for statement in SCHEMA:
        await execute(statement)


def _default_percent() -> float:
    from bot.partner_policy import get_partner_policy

    return get_partner_policy().level2_percent


def _check_scope(scope: str) -> None:
    if scope not in ("recipient", "branch"):
        raise PartnerCommissionError("Unknown second-line setting scope")


def _key(recipient: int, branch: int = 0) -> str:
    return f"{recipient}:{branch}" if branch else str(recipient)


async def _read_override(db, recipient: int, branch: int = 0) -> tuple[float | None, int]:
    row = await (await db.execute(
        """SELECT basis_points, revision FROM partner_l2_commission_settings
           WHERE recipient_telegram_id = ? AND branch_telegram_id = ?""",
        (recipient, branch),
    )).fetchone()
    if row is None:
        return None, 0
    return (int(row[0]) / 100 if row[0] is not None else None), int(row[1])


async def _read_setting(db, target: int, scope: str) -> dict | None:
    user = await (await db.execute(
        """SELECT u.telegram_id, u.username, u.first_name, parent.telegram_id
           FROM users u LEFT JOIN users parent ON parent.id = u.referred_by
           WHERE u.telegram_id = ?""",
        (target,),
    )).fetchone()
    if user is None or (scope == "branch" and user[3] is None):
        return None
    recipient = int(user[3]) if scope == "branch" else target
    branch = target if scope == "branch" else 0
    default = _default_percent()
    fallback = default
    if branch:
        recipient_override, _ = await _read_override(db, recipient)
        if recipient_override is not None:
            fallback = recipient_override
    override, revision = await _read_override(db, recipient, branch)
    return {
        "telegram_id": target,
        "username": user[1],
        "first_name": user[2],
        "scope": scope,
        "recipient_telegram_id": recipient,
        "branch_telegram_id": branch,
        "effective_percent": fallback if override is None else override,
        "override_percent": override,
        "fallback_percent": fallback,
        "revision": revision,
        "source": "admin" if override is not None else ("recipient" if branch else "default"),
    }


async def get_level2_setting(telegram_id: int, *, scope: str = "recipient") -> dict | None:
    _telegram_id(telegram_id)
    _check_scope(scope)
    async with db_backend.connect() as db:
        return await _read_setting(db, telegram_id, scope)


async def set_level2_percent(
    actor_id: int,
    telegram_id: int,
    percent: float | None,
    *,
    expected_revision: int,
    scope: str = "recipient",
    expected_recipient_telegram_id: int | None = None,
    expected_fallback_percent: float | None = None,
) -> dict:
    _telegram_id(actor_id)
    if not config.is_admin(actor_id):
        raise PermissionError("Partner percentage changes require administrator access")
    _telegram_id(telegram_id)
    _check_scope(scope)
    points = None if percent is None else _basis_points(percent)
    value = None if points is None else points / 100
    if type(expected_revision) is not int or expected_revision < 0:
        raise PartnerCommissionError("Expected revision must be a nonnegative integer")
    if scope == "branch":
        _telegram_id(expected_recipient_telegram_id)
    async with db_backend.connect() as db:
        if not db_backend.is_postgres():
            await db.execute("BEGIN IMMEDIATE")
        try:
            # Serialize L2 mutations and invoice capture on the actual recipient.
            # Branch settings are scoped to a recipient/branch pair, never to a
            # branch alone, even if a referral attachment changes concurrently.
            recipient = expected_recipient_telegram_id if scope == "branch" else telegram_id
            suffix = " FOR UPDATE" if db_backend.is_postgres() else ""
            user = await (await db.execute(
                "SELECT telegram_id FROM users WHERE telegram_id = ?" + suffix,
                (recipient,),
            )).fetchone()
            if user is None:
                raise PartnerCommissionError("Existing user not found")
            before = await _read_setting(db, telegram_id, scope)
            if before is None or before["recipient_telegram_id"] != recipient:
                raise PartnerCommissionConflict("Referral branch changed; reload before saving")
            if expected_fallback_percent is not None and before["fallback_percent"] != expected_fallback_percent:
                raise PartnerCommissionConflict("Inherited percentage changed; reload before saving")
            if before["revision"] != expected_revision:
                raise PartnerCommissionConflict("Percentage changed; reload before saving")
            if before["override_percent"] == value:
                await db.rollback()
                return {**before, "changed": False}
            revision = expected_revision + 1
            await db.execute(
                """INSERT INTO partner_l2_commission_settings
                   (recipient_telegram_id, branch_telegram_id, basis_points, revision, updated_by_telegram_id)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(recipient_telegram_id, branch_telegram_id) DO UPDATE SET
                   basis_points = excluded.basis_points, revision = excluded.revision,
                   updated_by_telegram_id = excluded.updated_by_telegram_id,
                   updated_at = CURRENT_TIMESTAMP""",
                (recipient, before["branch_telegram_id"], points, revision, actor_id),
            )
            after = {
                **before,
                "override_percent": value,
                "effective_percent": before["fallback_percent"] if value is None else value,
                "revision": revision,
                "source": "admin" if value is not None else ("recipient" if scope == "branch" else "default"),
            }

            def audit_state(setting):
                keys = ("scope", "recipient_telegram_id", "branch_telegram_id", "effective_percent",
                        "override_percent", "fallback_percent", "revision", "source")
                return json.dumps({**{k: setting[k] for k in keys}, "level": 2}, sort_keys=True, allow_nan=False)

            await db.execute(
                """INSERT INTO partner_commission_audit
                   (id, actor_telegram_id, target_telegram_id, before_state, after_state)
                   VALUES (?, ?, ?, ?, ?)""",
                (uuid4().hex, actor_id, recipient, audit_state(before), audit_state(after)),
            )
            await db.commit()
            return {**after, "changed": True}
        except Exception:
            await db.rollback()
            raise


async def effective_level2_percent(db, recipient: int | None, branch: int = 0, *, default: float | None = None) -> float:
    default = _default_percent() if default is None else default
    if recipient is None:
        return default
    if branch:
        override, _ = await _read_override(db, recipient, branch)
        if override is not None:
            return override
    override, _ = await _read_override(db, recipient)
    return default if override is None else override


async def has_level2_branch_overrides(db, recipient: int) -> bool:
    row = await (await db.execute(
        """SELECT 1 FROM partner_l2_commission_settings s
           JOIN users child ON child.telegram_id = s.branch_telegram_id
           JOIN users parent ON parent.id = child.referred_by
           WHERE s.recipient_telegram_id = ? AND parent.telegram_id = s.recipient_telegram_id
           AND s.branch_telegram_id > 0 AND s.basis_points IS NOT NULL LIMIT 1""",
        (recipient,),
    )).fetchone()
    return row is not None


async def snapshot_level2_overrides(db, payer_user_id: int) -> str:
    """Freeze all active rates, with the actual L2 recipient locked if known."""
    suffix = " FOR SHARE OF recipient" if db_backend.is_postgres() else ""
    await (await db.execute(
        """SELECT recipient.telegram_id FROM users payer
           JOIN users direct ON direct.id = payer.referred_by
           JOIN users recipient ON recipient.id = direct.referred_by
           WHERE payer.id = ?""" + suffix,
        (payer_user_id,),
    )).fetchone()
    rows = await (await db.execute(
        """SELECT recipient_telegram_id, branch_telegram_id, basis_points
           FROM partner_l2_commission_settings WHERE basis_points IS NOT NULL"""
    )).fetchall()
    return json.dumps(
        {_key(int(row[0]), int(row[1])): int(row[2]) / 100 for row in rows},
        sort_keys=True, allow_nan=False,
    )


def frozen_level2_percent(raw: str | None, default: float, recipient: int | None, branch: int = 0) -> float:
    if raw is None or recipient is None:
        return default
    overrides = json.loads(raw)
    return float(overrides.get(_key(recipient, branch), overrides.get(_key(recipient), default)))
