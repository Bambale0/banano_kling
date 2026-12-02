"""Regression coverage for recipient/branch L2 policy and immutable invoices."""
import asyncio

import pytest

from bot import database
from bot import db as db_backend
from bot.partner_commission_settings import (
    PartnerCommissionConflict,
    PartnerCommissionError,
)
from bot.partner_level2_settings import get_level2_setting, set_level2_percent

ADMIN = 999999999
ROOT = 89601
A = 89602
B = 89603
PAYER_A = 89604
PAYER_B = 89605


async def _chain():
    root, a, b, payer_a, payer_b = [
        await database.get_or_create_user(i) for i in (ROOT, A, B, PAYER_A, PAYER_B)
    ]
    async with db_backend.connect() as db:
        for child, parent in ((a, root), (b, root), (payer_a, a), (payer_b, b)):
            await db.execute("UPDATE users SET referred_by = ? WHERE id = ?", (parent.id, child.id))
        await db.commit()
    return root, a, b, payer_a, payer_b


async def _invoice(order, payer):
    assert await database.create_transaction(order, payer.id, order, "test", 25, 1000)


async def _save_branch(percent, revision=0):
    return await set_level2_percent(
        ADMIN, A, percent, scope="branch", expected_revision=revision,
        expected_recipient_telegram_id=ROOT,
    )


async def test_second_line_default_zero_and_reset_only_affect_future_orders(monkeypatch):
    monkeypatch.setenv("PARTNER_LEVEL2_PERCENT", "7")
    root, _, _, payer_a, _ = await _chain()
    await _invoice("l2-default", payer_a)
    initial = await get_level2_setting(ROOT)
    assert initial["effective_percent"] == 7 and initial["override_percent"] is None
    zero = await set_level2_percent(ADMIN, ROOT, 0, expected_revision=0)
    assert zero["effective_percent"] == 0 and zero["override_percent"] == 0
    await _invoice("l2-zero", payer_a)
    reset = await set_level2_percent(ADMIN, ROOT, None, expected_revision=1)
    assert reset["effective_percent"] == 7 and reset["override_percent"] is None
    await _invoice("l2-reset", payer_a)
    for order, expected in (("l2-default", 70), ("l2-zero", 0), ("l2-reset", 70)):
        result = await database.complete_payment_atomic(order)
        assert result["referral_bonus"]["value"] == 300
        assert result["referral_bonus"]["level2_value"] == expected
        assert (await database.complete_payment_atomic(order))["already_completed"]
    assert (await database.get_or_create_user(root.telegram_id)).partner_balance_rub == 140
    assert (await database.get_partner_overview(ROOT))["level2_percent"] == 7
    report = await database.get_admin_finance_report()
    assert {r["order_id"]: r["level2_percent"] for r in report["partner_commissions"]} == {
        "l2-default": 7, "l2-zero": 0, "l2-reset": 7,
    }


async def test_branch_override_isolated_and_recipient_fallback(monkeypatch):
    monkeypatch.setenv("PARTNER_LEVEL2_PERCENT", "7")
    _, _, _, payer_a, payer_b = await _chain()
    await set_level2_percent(ADMIN, ROOT, 12.5, expected_revision=0)
    zero = await _save_branch(0)
    assert zero["recipient_telegram_id"] == ROOT and zero["effective_percent"] == 0
    await _invoice("l2-branch-zero", payer_a)
    await _invoice("l2-other-branch", payer_b)
    reset = await _save_branch(None, 1)
    assert reset["effective_percent"] == 12.5 and reset["override_percent"] is None
    await _invoice("l2-branch-reset", payer_a)
    for order, expected in (("l2-branch-zero", 0), ("l2-other-branch", 125), ("l2-branch-reset", 125)):
        assert (await database.complete_payment_atomic(order))["referral_bonus"]["level2_value"] == expected


async def test_branch_parent_change_does_not_transfer_override(monkeypatch):
    monkeypatch.setenv("PARTNER_LEVEL2_PERCENT", "7")
    _, a, _, payer_a, _ = await _chain()
    other = await database.get_or_create_user(89606)
    await _save_branch(0)
    async with db_backend.connect() as db:
        await db.execute("UPDATE users SET referred_by = ? WHERE id = ?", (other.id, a.id))
        await db.commit()
    with pytest.raises(PartnerCommissionConflict):
        await _save_branch(10, 1)
    await _invoice("l2-new-parent", payer_a)
    assert (await database.complete_payment_atomic("l2-new-parent"))["referral_bonus"]["level2_value"] == 70


async def test_old_terms_without_l2_snapshot_keep_original_rate(monkeypatch):
    monkeypatch.setenv("PARTNER_LEVEL2_PERCENT", "7")
    _, _, _, payer_a, _ = await _chain()
    async with db_backend.connect() as db:
        await db.execute(
            "INSERT INTO transactions(order_id,user_id,payment_id,provider,credits,amount_rub,status) VALUES ('old-l2',?,'old-l2','test',25,1000,'pending')",
            (payer_a.id,),
        )
        await db.execute(
            "INSERT INTO partner_payment_terms(order_id,level1_percent,level2_percent,level1_overrides_json) VALUES ('old-l2',30,7,'{}')"
        )
        await db.commit()
    await set_level2_percent(ADMIN, ROOT, 0, expected_revision=0)
    assert (await database.complete_payment_atomic("old-l2"))["referral_bonus"]["level2_value"] == 70


async def test_l2_legacy_path_uses_overrides_and_does_not_touch_l1(monkeypatch):
    monkeypatch.setenv("PARTNER_LEVEL2_PERCENT", "7")
    await _chain()
    await _save_branch(0)
    a = await database.credit_referral_commission(PAYER_A, 25, 1000)
    b = await database.credit_referral_commission(PAYER_B, 25, 1000)
    assert a["value"] == b["value"] == 300
    assert a["level2_value"] == 0 and b["level2_value"] == 70


async def test_l2_permissions_revision_and_append_only_audit():
    await _chain()
    with pytest.raises(PermissionError):
        await set_level2_percent(A, ROOT, 0, expected_revision=0)
    with pytest.raises(PartnerCommissionError):
        await set_level2_percent(ADMIN, ROOT, 100.01, expected_revision=0)
    outcomes = await asyncio.gather(
        set_level2_percent(ADMIN, ROOT, 0, expected_revision=0),
        set_level2_percent(ADMIN, ROOT, 9.5, expected_revision=0),
        return_exceptions=True,
    )
    assert sum(isinstance(r, PartnerCommissionConflict) for r in outcomes) == 1
    assert (await get_level2_setting(ROOT))["revision"] == 1
    async with db_backend.connect() as db:
        assert (await (await db.execute("SELECT COUNT(*) FROM partner_commission_audit")).fetchone())[0] == 1
