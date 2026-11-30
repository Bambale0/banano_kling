"""Authenticated job request lifecycle with only synthetic Telegram actors."""
import asyncio
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from cryptography.fernet import Fernet

from bot import astro_report_api, miniapp
from bot.config import config
from bot.services.astro_report_jobs import AstroReportJobs


def test_report_start_requires_consent_and_creates_fresh_jobs_per_click(tmp_path):
    async def run():
        async def synthetic_actor(_app, init_data):
            if init_data == "fixture-actor-one":
                return 101, {"platform": "telegram"}
            if init_data == "fixture-actor-two":
                return 202, {"platform": "telegram"}
            raise ValueError("synthetic signature rejected")

        async def verified(service, inputs):
            assert service == "natal"
            assert inputs == {"place_id": 498817, "date": "29.02.2000"}
            return {"schema_version": "astro.natal-facts.v1", "chart": {"bodies": {"Sun": {"lon": 3}}}}

        app = web.Application()
        astro_report_api.setup_astro_report_routes(app, "/mini-app", initialize_worker=False)
        app[astro_report_api.ASTRO_REPORT_JOBS] = AstroReportJobs(
            db_path=str(tmp_path / "queue.db"), data_key=Fernet.generate_key(),
            fingerprint_secret="synthetic-queue-secret",
        )
        with (patch.object(miniapp, "_get_user_context", synthetic_actor),
              patch.object(config, "is_admin", lambda _: True),
              patch.object(astro_report_api, "calculate_verified_facts", verified)):
            async with TestClient(TestServer(app)) as client:
                path = "/mini-app/api/astro/reports/start"
                body = {"init_data": "fixture-actor-one", "service_id": "natal",
                        "input": {"place_id": 498817, "date": "29.02.2000"}, "consent": True,
                        "request_id": "a" * 32}
                missing_consent = await client.post(path, json={**body, "consent": False})
                assert missing_consent.status == 400
                first = await client.post(path, json=body)
                assert first.status == 202, await first.text()
                job_id = (await first.json())["job_id"]
                second = await client.post(path, json=body)
                assert second.status == 202 and (await second.json())["job_id"] == job_id
                fresh = await client.post(path, json={**body, "request_id": "b" * 32})
                assert fresh.status == 202 and (await fresh.json())["job_id"] != job_id
                invalid_key = await client.post(path, json={**body, "request_id": "broken"})
                assert invalid_key.status == 400
                status = "/mini-app/api/astro/reports/status"
                own = await client.post(status, json={"init_data": "fixture-actor-one", "job_id": job_id})
                assert own.status == 200 and (await own.json())["status"] == "queued"
                other = await client.post(status, json={"init_data": "fixture-actor-two", "job_id": job_id})
                assert other.status == 404
                unsigned = await client.post(path, json={**body, "init_data": ""})
                assert unsigned.status == 401
                history_path = "/mini-app/api/astro/reports/history"
                history = await client.post(history_path, json={
                    "init_data": "fixture-actor-one", "service_id": "natal",
                })
                assert history.status == 200
                items = (await history.json())["jobs"]
                assert len(items) == 2 and any(item["job_id"] == job_id for item in items)
                assert "facts" not in items[0] and "report" not in items[0]
                other_history = await client.post(history_path, json={
                    "init_data": "fixture-actor-two", "service_id": "natal",
                })
                assert other_history.status == 200
                assert (await other_history.json())["jobs"] == []
                denied_history = await client.post(history_path, json={
                    "init_data": "", "service_id": "natal",
                })
                assert denied_history.status == 401
                jobs = app[astro_report_api.ASTRO_REPORT_JOBS]
                claim = await jobs.claim(worker_id="admin-worker")
                assert claim is not None and claim.job_id == job_id
                assert await jobs.reschedule(
                    job_id=job_id, worker_id="admin-worker", retry=False,
                    error_code="temporary_provider_failure",
                )
                # New click must never return the previous failed report.
                new_request = await client.post(path, json={**body, "request_id": "c" * 32})
                new_payload = await new_request.json()
                assert new_request.status == 202
                assert new_payload["job_id"] != job_id
                assert new_payload["status"] == "queued"
                # A transport replay of the ORIGINAL click stays idempotent.
                replay = await client.post(path, json=body)
                assert replay.status == 200
                assert (await replay.json())["job_id"] == job_id
                retry_path = "/mini-app/api/astro/reports/retry"
                no_consent = await client.post(retry_path, json={
                    "init_data": "fixture-actor-one", "job_id": job_id,
                    "consent": False,
                })
                assert no_consent.status == 400
                stranger = await client.post(retry_path, json={
                    "init_data": "fixture-actor-two", "job_id": job_id,
                    "consent": True,
                })
                assert stranger.status == 409
                retry = await client.post(retry_path, json={
                    "init_data": "fixture-actor-one", "job_id": job_id,
                    "consent": True,
                })
                assert retry.status == 202
                assert (await retry.json())["job_id"] == job_id
                assert (await jobs.status(owner_id=101, job_id=job_id))["status"] == "queued"
                duplicated = await client.post(retry_path, json={
                    "init_data": "fixture-actor-one", "job_id": job_id,
                    "consent": True,
                })
                assert duplicated.status == 409
                unsigned_retry = await client.post(retry_path, json={
                    "init_data": "", "job_id": job_id, "consent": True,
                })
                assert unsigned_retry.status == 401
    asyncio.run(run())


def test_astro_prices_read_current_catalog_without_billing_or_public_access(monkeypatch):
    monkeypatch.setenv("ASTRO_PUBLIC_FACTS_ENABLED", "0")
    from bot.services.astro_pricing import ASTRO_SERVICE_LABELS
    from bot.services.preset_manager import preset_manager

    async def run():
        async def actor(_app, token):
            if token == "admin":
                return 101, {"platform": "telegram"}
            if token == "other":
                return 202, {"platform": "telegram"}
            if token == "web":
                return 101, {"platform": "web"}
            raise ValueError("invalid signature")

        prices = {"natal": 50, "month": 30.25}
        app = web.Application()
        astro_report_api.setup_astro_report_routes(app, "/mini-app", initialize_worker=False)
        with (patch.object(miniapp, "_get_user_context", actor),
              patch.object(config, "is_admin", lambda uid: uid == 101),
              patch.object(preset_manager, "get_price_config",
                           lambda: {"service_prices": {"astro": dict(prices)}})):
            async with TestClient(TestServer(app)) as client:
                path = "/mini-app/api/astro/reports/prices"
                for token, status in (("", 401), ("bad", 401), ("other", 403), ("web", 403)):
                    denied = await client.post(path, json={"init_data": token})
                    assert denied.status == status
                first = await client.post(path, json={"init_data": "admin"})
                assert first.status == 200 and first.headers["Cache-Control"] == "no-store"
                payload = await first.json()
                assert payload["billing_enabled"] is False
                assert set(payload["prices"]) == set(ASTRO_SERVICE_LABELS)
                assert payload["prices"]["natal"] == 50
                assert payload["prices"]["month"] == 30.25
                assert payload["prices"]["solar"] is None
                monkeypatch.setenv("ASTRO_PUBLIC_FACTS_ENABLED", "1")
                public = await client.post(path, json={"init_data": "other"})
                assert public.status == 200 and await public.json() == payload
                for token, status in (("", 401), ("bad", 401), ("web", 403)):
                    denied = await client.post(path, json={"init_data": token})
                    assert denied.status == status
                denied_start = await client.post("/mini-app/api/astro/reports/start",
                                                 json={"init_data": "other"})
                assert denied_start.status == 403
                monkeypatch.setenv("ASTRO_PUBLIC_FACTS_ENABLED", "0")
                denied_again = await client.post(path, json={"init_data": "other"})
                assert denied_again.status == 403
                prices["natal"] = 51.5
                updated = await client.post(path, json={"init_data": "admin"})
                assert (await updated.json())["prices"]["natal"] == 51.5
                prices["month"] = -1
                invalid = await client.post(path, json={"init_data": "admin"})
                assert invalid.status == 503

    asyncio.run(run())


def test_public_report_purchase_consent_quote_owner_and_rollback(tmp_path, monkeypatch):
    from bot.services.astro_pricing import ASTRO_SERVICE_LABELS
    from bot.services.preset_manager import preset_manager
    from tests.test_astro_paid_queue import balance, create_wallet, facts, store

    monkeypatch.setenv("ASTRO_PUBLIC_FACTS_ENABLED", "1")
    monkeypatch.setenv("ASTRO_PUBLIC_REPORTS_ENABLED", "1")

    async def run():
        jobs = store(tmp_path)
        await create_wallet(jobs)
        app = web.Application()
        astro_report_api.setup_astro_report_routes(app, "/mini-app", initialize_worker=False)
        app[astro_report_api.ASTRO_REPORT_JOBS] = jobs
        prices = dict.fromkeys(ASTRO_SERVICE_LABELS, 10.25)

        async def actor(_app, token):
            if token == "buyer":
                return 1, {"platform": "telegram"}
            if token == "other":
                return 2, {"platform": "telegram"}
            if token == "web":
                return 1, {"platform": "web", "webstudio_session_verified": True}
            raise ValueError("bad signature")

        async def verified(_service, _input):
            return facts()

        with (patch.object(miniapp, "_get_user_context", actor),
              patch.object(config, "is_admin", lambda _: False),
              patch.object(preset_manager, "get_price_config", lambda: {"service_prices": {"astro": prices}}),
              patch.object(astro_report_api, "calculate_verified_facts", verified)):
            async with TestClient(TestServer(app)) as client:
                root = "/mini-app/api/astro/reports/"
                async def post(path, **data):
                    response = await client.post(root+path, json=data)
                    return response.status, await response.json() if response.content_type == "application/json" else {}

                body = {"init_data": "buyer", "service_id": "natal", "input": {},
                        "consent": True, "purchase_consent": True, "price_cents": 1025,
                        "request_id": "a"*32}
                status, catalog = await post("prices", init_data="buyer")
                assert status == 200 and catalog["billing_enabled"] is True
                assert (await post("start", **{**body, "purchase_consent": False}))[0] == 400
                assert (await post("start", **{**body, "price_cents": 1}))[0] == 409
                assert (await post("start", **{**body, "init_data": "web"}))[0] == 403
                assert await balance(jobs) == 100
                status, first = await post("start", **body)
                assert status == 202 and first["payment_state"] == "reserved"
                assert await balance(jobs) == 89.75
                prices["natal"] = 11
                status, replay = await post("start", **body)
                assert status == 202 and replay["job_id"] == first["job_id"]
                assert await balance(jobs) == 89.75
                assert (await post("start", **{**body, "request_id": "b"*32}))[0] == 409
                job_id = first["job_id"]
                assert (await post("status", init_data="other", job_id=job_id))[0] == 404
                assert (await post("retry", init_data="buyer", job_id=job_id, consent=True))[0] == 403
                monkeypatch.setenv("ASTRO_PUBLIC_REPORTS_ENABLED", "0")
                status, catalog = await post("prices", init_data="buyer")
                assert status == 200 and not catalog["billing_enabled"] and catalog["history_enabled"]
                assert (await post("start", **{**body, "request_id": "c"*32}))[0] == 403
                status, history = await post("history", init_data="buyer")
                assert status == 200 and history["jobs"][0]["job_id"] == job_id
                status, current = await post("status", init_data="buyer", job_id=job_id)
                assert status == 200 and current["payment_state"] == "reserved"
                claim = await jobs.claim(worker_id="worker")
                assert claim and claim.job_id == job_id
                assert await jobs.reschedule(job_id=job_id, worker_id="worker", retry=False,
                                             error_code="temporary_provider_failure")
                assert await balance(jobs) == 100
    asyncio.run(run())
