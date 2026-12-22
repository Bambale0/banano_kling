"""Browser paid job safety gates; synthetic accounts only, no real provider."""
from __future__ import annotations

import os
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import make_mocked_request

from bot import web_generation


class PaidGenerationAvailability(TestCase):
    def test_generation_cannot_start_without_checkout_and_durable_storage(self):
        with (
            patch.dict(os.environ, {"WEB_NATIVE_GENERATION_ENABLED": "1",
                                   "WEB_NATIVE_PAYMENTS_ENABLED": "0"}),
            patch.object(web_generation.config, "KIE_AI_API_KEY", "test-key"),
        ):
            self.assertFalse(web_generation._enabled())
        with (
            patch.dict(os.environ, {"WEB_NATIVE_GENERATION_ENABLED": "1",
                                   "WEB_NATIVE_PAYMENTS_ENABLED": "1"}),
            patch.object(web_generation.config, "KIE_AI_API_KEY", ""),
        ):
            self.assertFalse(web_generation._enabled())


class LinkedLegacyWalletFence(IsolatedAsyncioTestCase):
    async def test_verified_telegram_linked_browser_cannot_reserve_new_wallet(self):
        request = make_mocked_request(
            "POST", "/mini-app/api/web-auth/web-generation/create",
        )
        with (
            patch("bot.web_auth._valid_browser_origin", return_value=True),
            patch("bot.web_auth._session_account",
                  new=AsyncMock(return_value="a" * 32)),
            patch("bot.shared_accounts.store.linked_platforms",
                  new=AsyncMock(return_value=["telegram"])),
            patch.object(web_generation, "_enabled", return_value=True),
            patch.object(web_generation.config, "KIE_AI_API_KEY", "test-token"),
            patch.object(web_generation, "reserve_web_task",
                         new=AsyncMock(side_effect=AssertionError("must not spend"))),
        ):
            response = await web_generation.create_generation(request)
        self.assertEqual(response.status, 409)

    async def test_unlinked_web_actor_fails_closed_when_generation_disabled(self):
        request = make_mocked_request(
            "POST", "/mini-app/api/web-auth/web-generation/create",
        )
        with (
            patch("bot.web_auth._valid_browser_origin", return_value=True),
            patch("bot.web_auth._session_account",
                  new=AsyncMock(return_value="a" * 32)),
            patch("bot.shared_accounts.store.linked_platforms",
                  new=AsyncMock(return_value=[])),
            patch.object(web_generation, "_enabled", return_value=False),
            patch.object(web_generation, "reserve_web_task",
                         new=AsyncMock(side_effect=AssertionError("must not spend"))),
        ):
            response = await web_generation.create_generation(request)
        self.assertEqual(response.status, 503)


class RollbackRecovery(IsolatedAsyncioTestCase):
    async def test_fallback_worker_probes_pending_jobs_while_off(self):
        """No new launches, but reserved prior orders must not be abandoned."""
        from unittest.mock import MagicMock

        database = AsyncMock()
        rows = AsyncMock()
        rows.fetchall.return_value = []
        database.execute.return_value = rows
        context = MagicMock()
        context.__aenter__ = AsyncMock(return_value=database)
        context.__aexit__ = AsyncMock(return_value=None)
        with (
            patch.object(web_generation.config, "KIE_AI_API_KEY", "test-key"),
            patch.object(web_generation, "_enabled", return_value=False),
            patch.object(web_generation, "_pending_web_tasks_exist",
                         new=AsyncMock(return_value=True)),
            patch.object(web_generation, "ensure_web_tasks_schema",
                         new=AsyncMock()) as ensure,
            patch.object(web_generation.db_backend, "connect", return_value=context),
        ):
            self.assertEqual(await web_generation.run_worker_tick(), [])
            ensure.assert_awaited_once()


class DirectWalletReserveFence(IsolatedAsyncioTestCase):
    async def test_no_internal_paid_adapter_can_reserve_a_linked_legacy_wallet(self):
        with (
            patch("bot.shared_accounts.store.linked_platforms",
                  new=AsyncMock(return_value=["telegram"])),
            patch.object(web_generation, "_enabled", return_value=True),
            patch.object(web_generation, "ensure_web_tasks_schema",
                         new=AsyncMock(side_effect=AssertionError("no schema/money"))),
        ):
            response = await web_generation.reserve_web_task(
                "a" * 32, {}, "1.0000", 10000,
            )
        self.assertEqual(response.status, 409)

    async def test_omni_asset_launch_uses_the_same_linked_wallet_fence(self):
        from bot import web_omni_assets

        request = make_mocked_request(
            "POST", "/mini-app/api/web-auth/web-omni/assets/create",
        )
        with (
            patch("bot.web_auth._valid_browser_origin", return_value=True),
            patch("bot.web_auth._session_account",
                  new=AsyncMock(return_value="a" * 32)),
            patch("bot.shared_accounts.store.linked_platforms",
                  new=AsyncMock(return_value=["telegram"])),
            patch.object(web_generation, "_enabled", return_value=True),
            patch.object(web_omni_assets, "_prepare",
                         new=AsyncMock(side_effect=AssertionError("no provider"))),
        ):
            response = await web_omni_assets.create_asset(request)
        self.assertEqual(response.status, 409)


class PostgresWorkerRowRecovery(IsolatedAsyncioTestCase):
    async def test_worker_claims_real_task_and_phase_from_postgres_row(self):
        """The PG adapter iterates mapping keys, not column values."""
        from unittest.mock import MagicMock

        from bot.postgres_aiosqlite import PostgresRow

        task_id = "web_" + "a" * 32
        record = PostgresRow(["task_id", "phase"], (task_id, "provider"))
        connection = AsyncMock()
        rows = AsyncMock()
        rows.fetchall.return_value = [record]
        claimed = MagicMock(rowcount=1)
        connection.execute.side_effect = [rows, claimed]
        context = MagicMock()
        context.__aenter__ = AsyncMock(return_value=connection)
        context.__aexit__ = AsyncMock(return_value=None)
        task_row = PostgresRow(["task_id", "phase"], (task_id, "checking"))
        with (
            patch.object(web_generation.config, "KIE_AI_API_KEY", "test-key"),
            patch.object(web_generation, "_enabled", return_value=True),
            patch.object(web_generation, "ensure_web_tasks_schema", new=AsyncMock()),
            patch.object(web_generation.db_backend, "connect", return_value=context),
            patch.object(web_generation, "_task_row", new=AsyncMock(return_value=task_row)) as lookup,
            patch.object(web_generation, "_process_task", new=AsyncMock()) as process,
        ):
            self.assertEqual(await web_generation.run_worker_tick(), [task_id])
        lookup.assert_awaited_once_with(task_id)
        process.assert_awaited_once_with(task_row, claimed_from="provider")
        claim_params = connection.execute.await_args_list[1].args[1]
        self.assertEqual(claim_params[0], "checking")
        self.assertEqual(claim_params[3:5], (task_id, "provider"))

    async def test_release_uses_real_owner_and_reserve_from_postgres_row(self):
        from unittest.mock import MagicMock

        from bot.postgres_aiosqlite import PostgresRow

        task_id, owner = "web_" + "a" * 32, "b" * 32
        record = PostgresRow(
            ["task_id", "account_id", "media_type", "model", "status", "phase", "provider_task_id",
             "request_json", "cost", "reservation_key"],
            (task_id, owner, "image", "banana_3", "pending", "releasing", None, "{}", "10.00", "reserve:test"),
        )
        connection = AsyncMock()
        context = MagicMock()
        context.__aenter__ = AsyncMock(return_value=connection)
        context.__aexit__ = AsyncMock(return_value=None)
        wallet = MagicMock()
        wallet.apply = AsyncMock()
        with (
            patch.object(web_generation, "WalletService", return_value=wallet),
            patch.object(web_generation, "_task_update", new=AsyncMock()) as update,
            patch.object(web_generation.db_backend, "connect", return_value=context),
        ):
            await web_generation._release_failed(record, "provider_rejected")
        self.assertEqual(update.await_args.args, (task_id, "releasing"))
        wallet.apply.assert_awaited_once_with(owner, "release", "10.00", "web:release:" + task_id,
                                             reference_key="reserve:test")
        final_params = connection.execute.await_args.args[1]
        self.assertEqual((final_params[0], final_params[2]), ("provider_rejected", task_id))
        self.assertIsInstance(final_params[1], int)
