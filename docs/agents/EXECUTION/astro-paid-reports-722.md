# Astro #722 paid report release

Scope: tanyapi only. No tariff changes, KSU untouched.
Existing seven local calculations remain free, administrators retain their free report flow.
Ordinary Telegram users explicitly consent to the displayed price and data storage.
New paid job and balance reservation occur in one transaction with a durable job-bound charge
record in integer hundredths of a banana. Existing PostgreSQL NUMERIC(12,4) balance uses Decimal.
Paid admission is capped at two outstanding reports per owner and 30 globally.
Replay by authenticated owner/request ID is deduplicated; accepted price is immutable.
Worker retries keep the same reservation and checkpoints. Terminal failure, exhausted lease,
24-hour paid deadline, expiry or owner deletion release the reservation once. Completion captures
the reservation and creates the delivery outbox entry atomically. Refunded orders cannot use the
admin manual-retry endpoint; a new order requires explicit purchase consent. Completed reports
are readable in owner-scoped history and delivered by existing PDF outbox.
Rollback new purchases with ASTRO_PUBLIC_REPORTS_ENABLED=0, keeping this worker/settlement
implementation running for already accepted orders. Do not roll back to a pre-billing image
while any paid job remains reserved. Never manually edit user balances or bypass required CI.

Local: 36 focused backend tests plus 12 PDF/delivery tests, 52 frontend tests, TypeScript, Ruff,
E2E script syntax and diff validation passed. New isolated PostgreSQL concurrency smoke and
public buyer Playwright scenario added to the existing mandatory CI; they must succeed before
release. Local isolated PG setup was rejected by fixture guard, retry blocked; PG result is not
claimed. Existing production tariffs confirmed configured for all seven reports (30 or 50).
Verify production SHA, new purchase flag, health, queue and logs after normal deploy.
