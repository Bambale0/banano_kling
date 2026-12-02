"""Persistent, encrypted owner-scoped Astro queue with fenced job leases.

SQLite/PostgreSQL use the existing bot.db adapter. Every transition is a
conditional SQL update; workers cannot complete a job after losing their lease.
A crash may repeat an in-flight KIE call (the vendor offers no guaranteed
exactly-once charged request); completed checkpoint sections are never redone.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
import time
from dataclasses import dataclass
from decimal import Decimal
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken

from bot import db
from bot.services.astro_report_pipeline import (
    ReportPlan,
    _fact_catalog,
    report_fingerprint,
)

_RECOVERABLE_ERRORS = frozenset({
    "temporary_provider_failure", "internal_retry", "lease_exhausted",
    "section_validation_failed", "invalid_report_content",
})


@dataclass(frozen=True)
class AstroJobPolicy:
    max_attempts: int = 4
    max_manual_retries: int = 2
    retry_base_seconds: int = 5
    retry_max_seconds: int = 300
    lease_seconds: int = 180
    circuit_failures: int = 4
    circuit_cooldown_seconds: int = 120
    retention_days: int = 90

    def __post_init__(self):
        if not (1 <= self.max_attempts <= 20
                and 1 <= self.max_manual_retries <= 8
                and 1 <= self.retry_base_seconds <= self.retry_max_seconds <= 86400
                and 10 <= self.lease_seconds <= 3600
                and 1 <= self.circuit_failures <= 100
                and 1 <= self.circuit_cooldown_seconds <= 86400
                and 1 <= self.retention_days <= 365):
            raise ValueError("Invalid Astro queue policy")

    @classmethod
    def from_env(cls):
        return cls(
            max_attempts=int(os.getenv("ASTRO_REPORT_MAX_ATTEMPTS", "4")),
            max_manual_retries=int(os.getenv("ASTRO_REPORT_MAX_MANUAL_RETRIES", "2")),
            retry_base_seconds=int(os.getenv("ASTRO_REPORT_RETRY_BASE_SECONDS", "5")),
            retry_max_seconds=int(os.getenv("ASTRO_REPORT_RETRY_MAX_SECONDS", "300")),
            lease_seconds=int(os.getenv("ASTRO_REPORT_LEASE_SECONDS", "180")),
            circuit_failures=int(os.getenv("ASTRO_REPORT_CIRCUIT_FAILURES", "4")),
            circuit_cooldown_seconds=int(os.getenv("ASTRO_REPORT_CIRCUIT_COOLDOWN_SECONDS", "120")),
            retention_days=int(os.getenv("ASTRO_REPORT_RETENTION_DAYS", "90")),
        )


@dataclass(frozen=True)
class ClaimedAstroJob:
    job_id: str
    owner_id: int
    fingerprint: str
    service_id: str
    facts: dict
    attempt: int
    worker_id: str


async def _create_astro_table(conn, sql: str) -> None:
    """PostgreSQL adapter skips generic SQLite CREATE; use native DDL."""
    if db.is_postgres():
        await conn.execute_native_ddl(sql)
    else:
        await conn.execute(sql)


class AstroInsufficientBalance(ValueError):
    """The atomic reservation cannot be covered by the current balance."""


class AstroPurchaseCapacity(ValueError):
    """Paid admission is bounded; callers can retry later without a debit."""


class AstroReportJobs:
    def __init__(
        self, *, db_path: str | None = None, fingerprint_secret: str,
        data_key: bytes | str, policy: AstroJobPolicy | None = None,
    ):
        if not fingerprint_secret or len(fingerprint_secret) < 12:
            raise ValueError("ASTRO_REPORT_FINGERPRINT_SECRET is required")
        self.db_path = db_path
        self.fingerprint_secret = fingerprint_secret
        self.data_key = data_key
        self.policy = policy or AstroJobPolicy.from_env()
        self._cipher = Fernet(data_key)
        self._initialized = False
        self._init_lock = asyncio.Lock()

    @classmethod
    def from_env(cls):
        secret = os.getenv("ASTRO_REPORT_FINGERPRINT_SECRET", "")
        key = os.getenv("ASTRO_REPORT_DATA_KEY", "")
        return cls(fingerprint_secret=secret, data_key=key, policy=AstroJobPolicy.from_env())

    def _connect(self):
        return db.connect(self.db_path)

    def _seal(self, value: dict, *, max_bytes: int = 250_000) -> str:
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")
        if len(raw) > max_bytes:
            raise ValueError("Astro report facts too large")
        return self._cipher.encrypt(raw).decode("ascii")

    def _unseal(self, text: str) -> dict:
        try:
            data = json.loads(self._cipher.decrypt(text.encode("ascii")))
        except (InvalidToken, ValueError, TypeError, UnicodeDecodeError) as exc:
            raise ValueError("Astro report payload cannot be decrypted") from exc
        if not isinstance(data, dict):
            raise TypeError("Astro report payload format invalid")
        return data

    async def initialize(self):
        if self._initialized:
            return
        async with self._init_lock:
            if self._initialized:
                return
            async with self._connect() as conn:
                await _create_astro_table(conn, """
                    CREATE TABLE IF NOT EXISTS astro_report_jobs (
                        job_id TEXT PRIMARY KEY,
                        owner_id BIGINT NOT NULL,
                        fingerprint TEXT NOT NULL,
                        service_id TEXT NOT NULL,
                        facts_sealed TEXT NOT NULL,
                        report_sealed TEXT,
                        status TEXT NOT NULL,
                        attempts INTEGER NOT NULL DEFAULT 0,
                        next_run_at BIGINT NOT NULL,
                        lease_until BIGINT NOT NULL DEFAULT 0,
                        worker_id TEXT,
                        error_code TEXT,
                        created_at BIGINT NOT NULL,
                        updated_at BIGINT NOT NULL,
                        expires_at BIGINT NOT NULL,
                        consent_version TEXT NOT NULL,
                        UNIQUE (owner_id, fingerprint)
                    )
                """)
                await _create_astro_table(conn, "CREATE INDEX IF NOT EXISTS idx_astro_jobs_due "
                                   "ON astro_report_jobs (status, next_run_at, lease_until)")
                await _create_astro_table(conn, "CREATE INDEX IF NOT EXISTS idx_astro_jobs_owner "
                                   "ON astro_report_jobs (owner_id, created_at)")
                await _create_astro_table(conn, """
                    CREATE TABLE IF NOT EXISTS astro_report_circuit (
                        provider TEXT PRIMARY KEY, failures INTEGER NOT NULL,
                        opened_until BIGINT NOT NULL
                    )
                """)
                await conn.execute("INSERT INTO astro_report_circuit "
                                   "(provider, failures, opened_until) VALUES ('kie', 0, 0) "
                                   "ON CONFLICT (provider) DO NOTHING")
                # Separate table avoids an unsafe ALTER of an existing encrypted jobs schema.
                # At most one explicit paid requeue is permitted for any job ID.
                await _create_astro_table(conn, """
                    CREATE TABLE IF NOT EXISTS astro_report_manual_retry (
                        job_id TEXT PRIMARY KEY,
                        retried_at BIGINT NOT NULL
                    )
                """)
                # Preserve existing manual-retry history and count additional
                # explicitly consented recovery attempts separately.
                await _create_astro_table(conn, """
                    CREATE TABLE IF NOT EXISTS astro_report_manual_retry_extra (
                        job_id TEXT PRIMARY KEY,
                        extra_retries INTEGER NOT NULL DEFAULT 0
                    )
                """)
                await _create_astro_table(conn, """
                    CREATE TABLE IF NOT EXISTS astro_report_deliveries (
                        job_id TEXT NOT NULL, event_kind TEXT NOT NULL,
                        owner_id BIGINT NOT NULL, status TEXT NOT NULL,
                        worker_id TEXT, lease_until BIGINT NOT NULL DEFAULT 0,
                        next_run_at BIGINT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                        delivered_at BIGINT, message_id BIGINT, error_code TEXT,
                        updated_at BIGINT NOT NULL,
                        PRIMARY KEY (job_id, event_kind)
                    )
                """)
                await _create_astro_table(conn, "CREATE INDEX IF NOT EXISTS idx_astro_deliveries_due "
                                   "ON astro_report_deliveries (status, next_run_at, lease_until)")
                await _create_astro_table(conn, """
                    CREATE TABLE IF NOT EXISTS astro_report_charges (
                        job_id TEXT PRIMARY KEY,
                        owner_id BIGINT NOT NULL,
                        amount_cents BIGINT NOT NULL CHECK (amount_cents > 0),
                        state TEXT NOT NULL CHECK (state IN ('reserved', 'captured', 'refunded')),
                        created_at BIGINT NOT NULL,
                        settled_at BIGINT
                    )
                """)
                await _create_astro_table(conn, "CREATE INDEX IF NOT EXISTS idx_astro_charges_state "
                                    "ON astro_report_charges (state, owner_id)")
                await conn.commit()
            self._initialized = True

    def request_job_id(self, owner_id: int, request_id: str) -> str:
        if not isinstance(request_id, str) or not re.fullmatch(r"[0-9a-f]{32}", request_id):
            raise ValueError("Invalid Astro request id")
        return hmac.new(
            self.fingerprint_secret.encode("utf-8"),
            f"astro-job:v1:{owner_id}:{request_id}".encode("ascii"),
            hashlib.sha256,
        ).hexdigest()[:32]

    async def purchase_quote(self, *, owner_id: int, request_id: str) -> int | None:
        job_id = self.request_job_id(owner_id, request_id)
        await self.initialize()
        async with self._connect() as conn:
            row = await (await conn.execute(
                "SELECT amount_cents FROM astro_report_charges WHERE owner_id=? AND job_id=?",
                (owner_id, job_id),
            )).fetchone()
        return int(row[0]) if row else None

    async def enqueue(
        self, *, owner_id: int, plan: ReportPlan, facts: dict,
        consent: bool, now: int | None = None,
        request_id: str | None = None,
        price_cents: int | None = None,
    ) -> str:
        if consent is not True:
            raise ValueError("Explicit Astro birth-data storage consent required")
        if type(owner_id) is not int or owner_id <= 0:
            raise ValueError("Invalid report owner")
        if request_id is not None and (
            not isinstance(request_id, str) or not re.fullmatch(r"[0-9a-f]{32}", request_id)
        ):
            raise ValueError("Invalid Astro request id")
        if price_cents is not None and (
            type(price_cents) is not int or not 0 < price_cents <= 100_000_000
            or request_id is None
        ):
            raise ValueError("Invalid paid Astro quote or request id")
        now = int(time.time()) if now is None else now
        approved = _fact_catalog(facts)
        # A new click gets a fresh namespace; a replay of that same click must
        # return the same job without triggering a second paid request.
        job_id = (
            self.request_job_id(owner_id, request_id)
            if request_id is not None else uuid4().hex
        )
        fingerprint = report_fingerprint(
            owner_id=owner_id, plan=plan, facts=approved,
            secret=self.fingerprint_secret, generation_id=job_id,
        )
        sealed = self._seal(approved)
        await self.initialize()
        # Deduplicate only HTTP replays of the same click, not birth facts.
        await self.purge_expired(now=now)
        async with self._connect() as conn:
            if price_cents is not None:
                if db.is_postgres():
                    await conn.execute("SELECT pg_advisory_xact_lock(?)", (80420161122,))
                else:
                    await conn.execute("BEGIN IMMEDIATE")
            cursor = await conn.execute("""
                INSERT INTO astro_report_jobs (
                    job_id, owner_id, fingerprint, service_id, facts_sealed,
                    status, next_run_at, created_at, updated_at, expires_at, consent_version
                ) VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?, 'astro-consent-v1')
                ON CONFLICT DO NOTHING
            """, (job_id, owner_id, fingerprint, plan.service_id, sealed,
                  now, now, now, now + 86400 * self.policy.retention_days))
            inserted = cursor.rowcount == 1
            charge = await (await conn.execute(
                "SELECT owner_id, amount_cents FROM astro_report_charges WHERE job_id=?", (job_id,)
            )).fetchone()
            if charge and (inserted or int(charge[0]) != owner_id
                           or (price_cents is not None and int(charge[1]) != price_cents)):
                raise ValueError("Astro purchase request id reused")
            if price_cents is not None and not charge:
                if not inserted:
                    raise ValueError("Astro purchase request id belongs to a free report")
                count = await (await conn.execute("""
                    SELECT COUNT(*), COALESCE(SUM(CASE WHEN owner_id=? THEN 1 ELSE 0 END), 0)
                    FROM astro_report_charges WHERE state='reserved'
                """, (owner_id,))).fetchone()
                if int(count[0]) >= 30 or int(count[1]) >= 2:
                    raise AstroPurchaseCapacity("Astro purchase queue is full")
                amount = Decimal(price_cents) / 100 if db.is_postgres() else price_cents / 100
                debit = await conn.execute("""
                    UPDATE users SET credits=credits-?, updated_at=CURRENT_TIMESTAMP
                    WHERE telegram_id=? AND credits>=?
                """, (amount, owner_id, amount))
                if debit.rowcount != 1:
                    raise AstroInsufficientBalance("Insufficient Astro balance")
                await conn.execute("""
                    INSERT INTO astro_report_charges (job_id, owner_id, amount_cents, state, created_at)
                    VALUES (?, ?, ?, 'reserved', ?)
                """, (job_id, owner_id, price_cents, now))
            cursor = await conn.execute(
                "SELECT job_id, fingerprint FROM astro_report_jobs WHERE job_id=? AND owner_id=?",
                (job_id, owner_id),
            )
            row = await cursor.fetchone()
            if row and str(row[1]) != fingerprint:
                raise ValueError("Astro request id reused with different source facts")
            await conn.commit()
        if not row:
            raise RuntimeError("Astro enqueue did not persist")
        return str(row[0])

    async def has_paid_history(self, *, owner_id: int) -> bool:
        await self.initialize()
        async with self._connect() as conn:
            row = await (await conn.execute("""
                SELECT 1 FROM astro_report_charges c JOIN astro_report_jobs j ON j.job_id=c.job_id
                WHERE c.owner_id=? AND j.expires_at>? LIMIT 1
            """, (owner_id, int(time.time())))).fetchone()
        return row is not None

    async def paid_state(self, *, owner_id: int, job_id: str) -> str | None:
        await self.initialize()
        async with self._connect() as conn:
            row = await (await conn.execute(
                "SELECT state FROM astro_report_charges WHERE owner_id=? AND job_id=?",
                (owner_id, job_id),
            )).fetchone()
        return str(row[0]) if row else None

    async def _settle_charge(self, conn, job_id: str, now: int, *, success: bool):
        """Fenced by the caller's job transition, in the SAME transaction."""
        row = await (await conn.execute("""
            UPDATE astro_report_charges SET state=?, settled_at=?
            WHERE job_id=? AND state='reserved' RETURNING owner_id, amount_cents
        """, ("captured" if success else "refunded", now, job_id))).fetchone()
        if row and not success:
            amount = Decimal(int(row[1])) / 100 if db.is_postgres() else int(row[1]) / 100
            credit = await conn.execute("""
                UPDATE users SET credits=credits+?, updated_at=CURRENT_TIMESTAMP WHERE telegram_id=?
            """, (amount, int(row[0])))
            if credit.rowcount != 1:
                raise RuntimeError("Astro refund owner balance missing")

    async def retry_failed(
        self, *, owner_id: int, job_id: str, consent: bool,
        now: int | None = None,
    ) -> bool:
        """Bounded explicit retry after failed generation, preserving checkpoints.

        The retry count is durable across deploys. A conditional SQL update
        guards against concurrent duplicate clicks and excess vendor charges.
        """
        if type(owner_id) is not int or owner_id <= 0 or not isinstance(job_id, str):
            return False
        if len(job_id) != 32 or consent is not True:
            return False
        await self.initialize()
        now = int(time.time()) if now is None else now
        async with self._connect() as conn:
            cursor = await conn.execute("""
                UPDATE astro_report_jobs
                SET status='queued', attempts=0, next_run_at=?, updated_at=?,
                    lease_until=0, worker_id=NULL, error_code=NULL
                WHERE job_id=? AND owner_id=? AND status='failed'
                    AND NOT EXISTS (SELECT 1 FROM astro_report_charges c WHERE c.job_id=astro_report_jobs.job_id)
                    AND expires_at > ?
                    AND error_code IN (
                        'temporary_provider_failure', 'internal_retry', 'lease_exhausted',
                        'section_validation_failed', 'invalid_report_content'
                    )
                    AND (
                        CASE WHEN EXISTS (
                            SELECT 1 FROM astro_report_manual_retry r
                            WHERE r.job_id=astro_report_jobs.job_id
                        ) THEN 1 ELSE 0 END
                        + COALESCE((
                            SELECT extra_retries FROM astro_report_manual_retry_extra x
                            WHERE x.job_id=astro_report_jobs.job_id
                        ), 0)
                    ) < ?
            """, (now, now, job_id, owner_id, now, self.policy.max_manual_retries))
            accepted = cursor.rowcount == 1
            if accepted:
                used_before = await conn.execute(
                    "SELECT 1 FROM astro_report_manual_retry WHERE job_id=?", (job_id,)
                )
                if await used_before.fetchone():
                    await conn.execute("""
                        INSERT INTO astro_report_manual_retry_extra (job_id, extra_retries)
                        VALUES (?, 1) ON CONFLICT (job_id) DO UPDATE
                        SET extra_retries=astro_report_manual_retry_extra.extra_retries+1
                    """, (job_id,))
                else:
                    await conn.execute("""
                        INSERT INTO astro_report_manual_retry (job_id, retried_at)
                        VALUES (?, ?)
                    """, (job_id, now))
                await conn.execute("""
                    UPDATE astro_report_deliveries SET status='cancelled', updated_at=?
                    WHERE job_id=? AND event_kind='failed' AND status='pending'
                """, (now, job_id))
            await conn.commit()
        return accepted

    async def status(self, *, owner_id: int, job_id: str, now: int | None = None) -> dict | None:
        if type(owner_id) is not int or owner_id <= 0 or not isinstance(job_id, str):
            return None
        await self.initialize()
        now = int(time.time()) if now is None else now
        async with self._connect() as conn:
            cursor = await conn.execute("""
                SELECT j.service_id, j.status, j.attempts, j.error_code, j.report_sealed,
                    (CASE WHEN r.job_id IS NULL THEN 0 ELSE 1 END +
                     COALESCE(x.extra_retries, 0)) AS retry_count, c.state, c.amount_cents
                FROM astro_report_jobs j
                LEFT JOIN astro_report_manual_retry r ON r.job_id=j.job_id
                LEFT JOIN astro_report_manual_retry_extra x ON x.job_id=j.job_id
                LEFT JOIN astro_report_charges c ON c.job_id=j.job_id
                WHERE j.job_id=? AND j.owner_id=? AND j.expires_at > ?
            """, (job_id, owner_id, now))
            row = await cursor.fetchone()
        if not row:
            return None
        output = {"job_id": job_id, "service_id": row[0], "status": row[1],
                  "attempts": row[2], "error_code": row[3],
                  "retry_available": (
                      row[1] == "failed" and row[3] in _RECOVERABLE_ERRORS
                      and int(row[5]) < self.policy.max_manual_retries and row[6] is None
                  )}
        if row[6] is not None:
            output["payment_state"] = str(row[6])
            output["price_cents"] = int(row[7])
        if row[1] == "completed":
            output["report"] = self._unseal(row[4])
        if row[1] in ("completed", "failed"):
            async with self._connect() as conn:
                cursor = await conn.execute("""
                    SELECT status FROM astro_report_deliveries
                    WHERE job_id=? AND owner_id=? AND event_kind=?
                """, (job_id, owner_id, row[1]))
                delivery = await cursor.fetchone()
            if delivery:
                output["telegram_delivery"] = str(delivery[0])
        return output

    async def claim(self, *, worker_id: str, now: int | None = None) -> ClaimedAstroJob | None:
        if not worker_id or len(worker_id) > 100:
            raise ValueError("Invalid worker id")
        await self.initialize()
        now = int(time.time()) if now is None else now
        async with self._connect() as conn:
            # A repeatedly crashed worker must not keep charging provider calls.
            exhausted = await conn.execute("""
                UPDATE astro_report_jobs SET status='failed', worker_id=NULL,
                    lease_until=0, error_code='lease_exhausted', updated_at=?
                WHERE attempts >= ? AND expires_at > ? AND (
                    (status='running' AND lease_until <= ?) OR
                    (status='queued' AND next_run_at <= ?)
                ) RETURNING job_id
            """, (now, self.policy.max_attempts, now, now, now))
            for expired in await exhausted.fetchall():
                await self._settle_charge(conn, str(expired[0]), now, success=False)
                await conn.execute("""
                    INSERT INTO astro_report_deliveries (job_id, event_kind, owner_id, status, next_run_at, updated_at)
                    SELECT job_id, 'failed', owner_id, 'pending', ?, ? FROM astro_report_jobs WHERE job_id=?
                    ON CONFLICT (job_id, event_kind) DO NOTHING
                """, (now, now, str(expired[0])))
            cursor = await conn.execute("""
                WITH candidate AS (
                    SELECT job_id FROM astro_report_jobs
                    WHERE expires_at > ? AND attempts < ? AND (
                        (status='queued' AND next_run_at <= ?)
                        OR (status='running' AND lease_until <= ?)
                    )
                    ORDER BY next_run_at, created_at, job_id LIMIT 1
                )
                UPDATE astro_report_jobs SET status='running', worker_id=?,
                    lease_until=?, attempts=attempts+1, updated_at=?
                WHERE job_id=(SELECT job_id FROM candidate)
                    AND expires_at > ? AND attempts < ?
                    AND ((status='queued' AND next_run_at <= ?)
                         OR (status='running' AND lease_until <= ?))
                RETURNING job_id, owner_id, fingerprint, service_id,
                          facts_sealed, attempts
            """, (now, self.policy.max_attempts, now, now,
                  worker_id, now + self.policy.lease_seconds, now,
                  now, self.policy.max_attempts, now, now))
            row = await cursor.fetchone()
            await conn.commit()
        if not row:
            return None
        return ClaimedAstroJob(
            job_id=str(row[0]), owner_id=int(row[1]), fingerprint=str(row[2]),
            service_id=str(row[3]), facts=self._unseal(str(row[4])),
            attempt=int(row[5]), worker_id=worker_id,
        )

    async def heartbeat(self, *, job_id: str, worker_id: str, now: int | None = None) -> bool:
        await self.initialize()
        now = int(time.time()) if now is None else now
        async with self._connect() as conn:
            cursor = await conn.execute("""
                UPDATE astro_report_jobs SET lease_until=?, updated_at=?
                WHERE job_id=? AND worker_id=? AND status='running'
                  AND lease_until > ? AND expires_at > ?
            """, (now + self.policy.lease_seconds, now, job_id, worker_id, now, now))
            await conn.commit()
            return cursor.rowcount == 1

    async def complete(
        self, *, job_id: str, worker_id: str, report: dict, now: int | None = None,
    ) -> bool:
        await self.initialize()
        now = int(time.time()) if now is None else now
        if not isinstance(report, dict) or report.get("status") != "completed":
            raise ValueError("Only fully validated Astro reports can complete")
        # A 10k–18k-word Russian report can exceed 250KB in UTF-8.
        sealed = self._seal(report, max_bytes=3_000_000)
        async with self._connect() as conn:
            cursor = await conn.execute("""
                UPDATE astro_report_jobs SET status='completed',
                    report_sealed=?, facts_sealed='', worker_id=NULL,
                    lease_until=0, updated_at=?
                WHERE job_id=? AND worker_id=? AND status='running'
                  AND lease_until > ? AND expires_at > ?
            """, (sealed, now, job_id, worker_id, now, now))
            completed = cursor.rowcount == 1
            if completed:
                await self._settle_charge(conn, job_id, now, success=True)
                # Same transaction as report completion; no lost notification on crash.
                await conn.execute("""
                    INSERT INTO astro_report_deliveries (
                        job_id, event_kind, owner_id, status, next_run_at, updated_at
                    ) SELECT job_id, 'completed', owner_id, 'pending', ?, ?
                      FROM astro_report_jobs WHERE job_id=?
                    ON CONFLICT (job_id, event_kind) DO NOTHING
                """, (now, now, job_id))
            await conn.commit()
            return completed

    async def reschedule(
        self, *, job_id: str, worker_id: str, retry: bool,
        error_code: str, now: int | None = None,
    ) -> bool:
        await self.initialize()
        now = int(time.time()) if now is None else now
        if not error_code or len(error_code) > 80 or not error_code.replace("_", "").isalnum():
            raise ValueError("Invalid safe retry error code")
        async with self._connect() as conn:
            cursor = await conn.execute("""
                SELECT attempts FROM astro_report_jobs
                WHERE job_id=? AND worker_id=? AND status='running'
                    AND lease_until > ?
            """, (job_id, worker_id, now))
            row = await cursor.fetchone()
            if not row:
                return False
            attempts = int(row[0])
            resume = retry and attempts < self.policy.max_attempts
            delay = min(self.policy.retry_max_seconds,
                        self.policy.retry_base_seconds * 2 ** (attempts - 1))
            cursor = await conn.execute("""
                UPDATE astro_report_jobs SET status=?, worker_id=NULL,
                    lease_until=0, error_code=?, next_run_at=?, updated_at=?
                WHERE job_id=? AND worker_id=? AND status='running'
                    AND lease_until > ?
            """, ("queued" if resume else "failed", error_code, now + delay,
                  now, job_id, worker_id, now))
            changed = cursor.rowcount == 1
            if changed and not resume:
                await self._settle_charge(conn, job_id, now, success=False)
                await conn.execute("""
                    INSERT INTO astro_report_deliveries (
                        job_id, event_kind, owner_id, status, next_run_at, updated_at
                    ) SELECT job_id, 'failed', owner_id, 'pending', ?, ?
                      FROM astro_report_jobs WHERE job_id=?
                    ON CONFLICT (job_id, event_kind) DO UPDATE SET
                        status='pending', worker_id=NULL, lease_until=0,
                        next_run_at=excluded.next_run_at, attempts=0,
                        delivered_at=NULL, message_id=NULL, error_code=NULL,
                        updated_at=excluded.updated_at
                """, (now, now, job_id))
            await conn.commit()
            return changed

    async def circuit_allows(self, *, now: int | None = None) -> bool:
        await self.initialize()
        now = int(time.time()) if now is None else now
        async with self._connect() as conn:
            cursor = await conn.execute(
                "SELECT opened_until FROM astro_report_circuit WHERE provider='kie'"
            )
            row = await cursor.fetchone()
        return bool(row) and int(row[0]) <= now

    async def circuit_failure(self, *, now: int | None = None):
        await self.initialize()
        now = int(time.time()) if now is None else now
        async with self._connect() as conn:
            await conn.execute("""
                UPDATE astro_report_circuit SET failures=failures+1,
                    opened_until=CASE WHEN failures+1 >= ? THEN ? ELSE opened_until END
                WHERE provider='kie'
            """, (self.policy.circuit_failures,
                  now + self.policy.circuit_cooldown_seconds))
            await conn.commit()

    async def circuit_success(self):
        await self.initialize()
        async with self._connect() as conn:
            await conn.execute("UPDATE astro_report_circuit SET failures=0, opened_until=0 "
                               "WHERE provider='kie'")
            await conn.commit()

    async def list_owner(
        self, *, owner_id: int, service_id: str | None = None,
        limit: int = 30, now: int | None = None,
    ) -> list[dict]:
        """Owner-only metadata without source facts or generated sections."""
        if type(owner_id) is not int or owner_id <= 0:
            raise ValueError("Invalid Astro history owner")
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("Invalid Astro history limit")
        if service_id is not None and service_id not in (
            "natal", "compatibility", "karma", "year", "month", "solar", "lunar",
        ):
            raise ValueError("Invalid Astro history service")
        await self.initialize()
        now = int(time.time()) if now is None else now
        where_service = " AND j.service_id = ?" if service_id else ""
        params = (owner_id, now, service_id, limit) if service_id else (owner_id, now, limit)
        async with self._connect() as conn:
            cursor = await conn.execute(
                "SELECT j.job_id, j.service_id, j.status, j.attempts, "
                "j.created_at, j.updated_at, j.error_code, "
                "(CASE WHEN r.job_id IS NULL THEN 0 ELSE 1 END + "
                "COALESCE(x.extra_retries, 0)) AS retry_count, c.state, c.amount_cents "
                "FROM astro_report_jobs j "
                "LEFT JOIN astro_report_manual_retry r ON r.job_id=j.job_id "
                "LEFT JOIN astro_report_manual_retry_extra x ON x.job_id=j.job_id "
                "LEFT JOIN astro_report_charges c ON c.job_id=j.job_id "
                "WHERE j.owner_id = ? AND j.expires_at > ?" + where_service +
                " ORDER BY j.created_at DESC, j.job_id DESC LIMIT ?",
                params,
            )
            rows = await cursor.fetchall()
        return [{
            "job_id": str(row[0]), "service_id": str(row[1]),
            "status": str(row[2]), "attempts": int(row[3]),
            "created_at": int(row[4]), "updated_at": int(row[5]),
            "error_code": row[6],
            "retry_available": (row[2] == "failed"
                                and row[6] in _RECOVERABLE_ERRORS
                                and int(row[7]) < self.policy.max_manual_retries and row[8] is None),
            **({"payment_state": str(row[8]), "price_cents": int(row[9])} if row[8] is not None else {}),
        } for row in rows]

    async def delete_owner(self, *, owner_id: int) -> int:
        if type(owner_id) is not int or owner_id <= 0:
            raise ValueError("Invalid owner")
        await self.initialize()
        async with self._connect() as conn:
            await conn.execute("DELETE FROM astro_report_deliveries WHERE owner_id=?", (owner_id,))
            await conn.execute("""
                DELETE FROM astro_report_manual_retry WHERE job_id IN (
                    SELECT job_id FROM astro_report_jobs WHERE owner_id=?
                )
            """, (owner_id,))
            await conn.execute("""
                DELETE FROM astro_report_manual_retry_extra WHERE job_id IN (
                    SELECT job_id FROM astro_report_jobs WHERE owner_id=?
                )
            """, (owner_id,))
            cursor = await conn.execute(
                "DELETE FROM astro_report_jobs WHERE owner_id=? RETURNING job_id", (owner_id,)
            )
            removed = await cursor.fetchall()
            for row in removed:
                await self._settle_charge(conn, str(row[0]), int(time.time()), success=False)
            await conn.commit()
            return len(removed)

    async def purge_expired(self, *, now: int | None = None) -> int:
        await self.initialize()
        now = int(time.time()) if now is None else now
        async with self._connect() as conn:
            overdue = await conn.execute("""
                UPDATE astro_report_jobs SET status='failed', worker_id=NULL,
                    lease_until=0, error_code='paid_deadline_exceeded', updated_at=?
                WHERE status IN ('queued','running') AND created_at<=? AND expires_at>?
                    AND EXISTS (SELECT 1 FROM astro_report_charges c
                                WHERE c.job_id=astro_report_jobs.job_id AND c.state='reserved')
                RETURNING job_id
            """, (now, now-86400, now))
            for row in await overdue.fetchall():
                job_id = str(row[0])
                await self._settle_charge(conn, job_id, now, success=False)
                await conn.execute("""
                    INSERT INTO astro_report_deliveries (job_id, event_kind, owner_id, status, next_run_at, updated_at)
                    SELECT job_id, 'failed', owner_id, 'pending', ?, ? FROM astro_report_jobs WHERE job_id=?
                    ON CONFLICT (job_id, event_kind) DO NOTHING
                """, (now, now, job_id))
            cursor = await conn.execute(
                "DELETE FROM astro_report_jobs WHERE expires_at <= ? RETURNING job_id", (now,)
            )
            removed = await cursor.fetchall()
            for row in removed:
                await self._settle_charge(conn, str(row[0]), now, success=False)
            await conn.execute("""
                DELETE FROM astro_report_manual_retry WHERE NOT EXISTS (
                    SELECT 1 FROM astro_report_jobs
                    WHERE astro_report_jobs.job_id=astro_report_manual_retry.job_id
                )
            """)
            await conn.execute("""
                DELETE FROM astro_report_manual_retry_extra WHERE NOT EXISTS (
                    SELECT 1 FROM astro_report_jobs
                    WHERE astro_report_jobs.job_id=astro_report_manual_retry_extra.job_id
                )
            """)
            await conn.execute("""
                DELETE FROM astro_report_deliveries WHERE NOT EXISTS (
                    SELECT 1 FROM astro_report_jobs
                    WHERE astro_report_jobs.job_id=astro_report_deliveries.job_id
                )
            """)
            await conn.commit()
            return len(removed)
