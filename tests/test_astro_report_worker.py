"""Worker executes entire reports and resumes after retry without redoing committed sections."""
import asyncio
import json
import time

from cryptography.fernet import Fernet

from bot.services.astro_kie_gpt6 import KieRetryableError
from bot.services.astro_report_jobs import AstroJobPolicy, AstroReportJobs
from bot.services.astro_report_pipeline import load_report_plan, report_fingerprint
from bot.services.astro_report_store import AstroReportSqlStore
from bot.services.astro_report_worker import AstroReportWorker


class Provider:
    def __init__(self):
        self.requests = []
        self.fail_once_at = 2

    async def analyze_text(self, *, user_instruction, system_prompt, json_response):
        section = json.loads(user_instruction)
        self.requests.append(section["section_id"])
        if len(self.requests) == self.fail_once_at:
            self.fail_once_at = -1
            raise KieRetryableError("fake 429")
        return json.dumps({"section_id": section["section_id"],
                           "text": "символический анализ " * (section["minimum_words"] + 10)})


def test_job_recovers_full_natal_after_provider_error_and_reuses_checkpoint(tmp_path, caplog):
    async def check():
        db_path = str(tmp_path / "reports.db")
        jobs = AstroReportJobs(
            db_path=db_path, fingerprint_secret="test-only-secret-for-hmac",
            data_key=Fernet.generate_key(),
            policy=AstroJobPolicy(retry_base_seconds=1, lease_seconds=20),
        )
        facts = {"schema_version": "astro.natal-facts.v1", "chart": {
            "bodies": {"Sun": {"lon": 11.2}},
        }}
        ident = await jobs.enqueue(owner_id=99, plan=load_report_plan("natal"),
                                   facts=facts, consent=True)
        provider = Provider()
        worker = AstroReportWorker(
            jobs=jobs, provider=provider,
            checkpoints=AstroReportSqlStore(db_path=db_path),
            is_admin=lambda owner: owner == 99,
        )
        assert await worker.run_once()
        assert (await jobs.status(owner_id=99, job_id=ident))["status"] == "queued"
        assert await worker.run_once(now=int(time.time()) + 5)
        response = await jobs.status(owner_id=99, job_id=ident)
        assert response["status"] == "completed"
        assert response["report"]["word_count"] >= load_report_plan("natal").min_total_words
        assert provider.requests.count(provider.requests[0]) == 1
        assert len(response["report"]["sections"]) == len(load_report_plan("natal").sections)
        assert await worker.run_once() is False
    with caplog.at_level('INFO', logger='bot.services.astro_report_worker'):
        asyncio.run(check())
    events = [record.getMessage() for record in caplog.records]
    assert any('astro_provider_call_started' in event for event in events)
    assert any('astro_provider_call_succeeded' in event for event in events)
    assert any('astro_provider_call_retryable' in event for event in events)
    assert any(f'section={load_report_plan("natal").sections[0].id}' in event
               for event in events)
    assert all('fake 429' not in event and 'символический анализ' not in event for event in events)


def test_revoked_admin_blocks_provider_without_starting_generation(tmp_path):
    async def check():
        db_path = str(tmp_path / "reports.db")
        jobs = AstroReportJobs(db_path=db_path, fingerprint_secret="test-only-secret-for-hmac",
                               data_key=Fernet.generate_key())
        ident = await jobs.enqueue(owner_id=99, plan=load_report_plan("natal"),
                                   facts={"schema_version": "v1", "chart": {}}, consent=True)
        provider = Provider()
        worker = AstroReportWorker(jobs=jobs, provider=provider,
                                   checkpoints=AstroReportSqlStore(db_path=db_path),
                                   is_admin=lambda _: False)
        assert await worker.run_once()
        assert not provider.requests
        assert (await jobs.status(owner_id=99, job_id=ident))["status"] == "failed"
    asyncio.run(check())


def test_worker_loop_survives_temporary_queue_database_outage(monkeypatch):
    async def run():
        worker = AstroReportWorker(jobs=object(), provider=object(),
                                   checkpoints=object(), is_admin=lambda _: True)
        stop = asyncio.Event()
        called = []

        async def unstable_run_once():
            called.append(1)
            if len(called) == 1:
                raise OSError("temporary database connection dropped")
            stop.set()
            return False

        monkeypatch.setattr(worker, "run_once", unstable_run_once)
        monkeypatch.setenv("ASTRO_REPORT_POLL_SECONDS", "0.25")
        await asyncio.wait_for(worker.run_forever(stop), timeout=2)
        assert len(called) == 2
    asyncio.run(run())


def test_invalid_section_does_not_open_provider_circuit(tmp_path):
    class InvalidContent:
        async def analyze_text(self, *, user_instruction, **kwargs):
            section = json.loads(user_instruction)
            return json.dumps({"section_id": section["section_id"],
                               "text": "Неподтверждённая позиция 299°. " * (section["minimum_words"] + 10)})

    async def check():
        jobs = AstroReportJobs(
            db_path=str(tmp_path / "astro.db"),
            fingerprint_secret="fixture-for-validation-guard",
            data_key=Fernet.generate_key(),
            policy=AstroJobPolicy(max_attempts=2, circuit_failures=2,
                                  retry_base_seconds=1, lease_seconds=20),
        )
        ident = await jobs.enqueue(owner_id=99, plan=load_report_plan("natal"),
                                   facts={"schema_version": "natal.v1",
                                          "chart": {"bodies": {"Sun": {"lon": 42.3}}}},
                                   consent=True)
        worker = AstroReportWorker(jobs=jobs, provider=InvalidContent(),
                                   checkpoints=AstroReportSqlStore(db_path=jobs.db_path),
                                   is_admin=lambda owner: owner == 99)
        # A previous provider transport failure must be cleared by a successful
        # provider response, even if a later local text proof rejects its content.
        await jobs.circuit_failure()
        assert await jobs.circuit_allows()
        assert await worker.run_once()
        assert (await jobs.status(owner_id=99, job_id=ident))["error_code"] == "section_validation_failed"
        await jobs.circuit_failure()
        assert await jobs.circuit_allows()  # KIE had responded successfully.
    asyncio.run(check())


def test_fresh_same_facts_reports_each_generate_all_sections(tmp_path):
    async def check():
        db_path = str(tmp_path / "independent-reports.db")
        jobs = AstroReportJobs(
            db_path=db_path, fingerprint_secret="fixture-for-fresh-report-tests",
            data_key=Fernet.generate_key(),
        )
        facts = {"schema_version": "astro.natal-facts.v1",
                 "chart": {"bodies": {"Sun": {"lon": 11.2}}}}
        plan = load_report_plan("natal")
        ids = [await jobs.enqueue(owner_id=99, plan=plan, facts=facts, consent=True,
                                  request_id=key * 32) for key in ("a", "b")]
        assert ids[0] != ids[1]
        provider = Provider()
        provider.fail_once_at = -1
        worker = AstroReportWorker(
            jobs=jobs, provider=provider,
            checkpoints=AstroReportSqlStore(db_path=db_path),
            is_admin=lambda owner: owner == 99,
        )
        assert await worker.run_once()
        assert await worker.run_once()
        for job_id in ids:
            result = await jobs.status(owner_id=99, job_id=job_id)
            assert result["status"] == "completed"
            assert len(result["report"]["sections"]) == len(plan.sections)
        assert len(provider.requests) == len(plan.sections) * 2
        assert await worker.run_once() is False
    asyncio.run(check())


def test_existing_legacy_fingerprint_job_remains_resumable_after_upgrade(tmp_path):
    async def check():
        db_path = str(tmp_path / "legacy-job.db")
        jobs = AstroReportJobs(
            db_path=db_path, fingerprint_secret="fixture-for-legacy-report-tests",
            data_key=Fernet.generate_key(),
        )
        facts = {"schema_version": "astro.natal-facts.v1",
                 "chart": {"bodies": {"Sun": {"lon": 11.2}}}}
        plan = load_report_plan("natal")
        ident = await jobs.enqueue(owner_id=99, plan=plan, facts=facts, consent=True)
        legacy_fingerprint = report_fingerprint(
            owner_id=99, plan=plan, facts=facts, secret=jobs.fingerprint_secret,
        )
        # Emulate a report created before per-generation fingerprints were added.
        async with jobs._connect() as conn:
            await conn.execute("UPDATE astro_report_jobs SET fingerprint=? WHERE job_id=?",
                               (legacy_fingerprint, ident))
            await conn.commit()
        provider = Provider()
        provider.fail_once_at = -1
        worker = AstroReportWorker(
            jobs=jobs, provider=provider,
            checkpoints=AstroReportSqlStore(db_path=db_path),
            is_admin=lambda owner: owner == 99,
        )
        assert await worker.run_once()
        assert (await jobs.status(owner_id=99, job_id=ident))["status"] == "completed"
        assert len(provider.requests) == len(plan.sections)
    asyncio.run(check())


def test_paid_nonadmin_report_survives_disabled_new_purchase_and_provider_retry(tmp_path, monkeypatch):
    from tests.test_astro_paid_queue import balance, create_wallet
    from tests.test_astro_report_jobs import facts, store

    monkeypatch.setenv("ASTRO_PUBLIC_REPORTS_ENABLED", "0")

    async def run():
        jobs = store(tmp_path)
        await create_wallet(jobs)
        ident = await jobs.enqueue(owner_id=1, plan=load_report_plan("natal"), facts=facts(),
                                   consent=True, request_id="a"*32, price_cents=2500)
        provider = Provider()
        worker = AstroReportWorker(jobs=jobs, provider=provider,
                                   checkpoints=AstroReportSqlStore(db_path=jobs.db_path),
                                   is_admin=lambda _: False)
        assert await worker.run_once()
        assert await balance(jobs) == 75
        assert (await jobs.status(owner_id=1, job_id=ident))["status"] == "queued"
        assert await worker.run_once(now=int(time.time())+10)
        state = await jobs.status(owner_id=1, job_id=ident)
        assert state["status"] == "completed" and state["payment_state"] == "captured"
        assert await balance(jobs) == 75
        assert provider.requests.count(provider.requests[0]) == 1
    asyncio.run(run())
