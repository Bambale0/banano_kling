# HTTP 503 recovery: HappyWan PostgreSQL worker (slice of #898)

Baseline: `86a260d25e12088bf714859c26557037d6630d44`, `tanyapi` only. Scope: the native HappyWan recovery worker, which already persists the original provider payload/key and uses receipt lookup before an idempotent retry. All other model adapters/surfaces remain separately tracked in #898; this slice does not advertise complete coverage.

## Evidence and remedy
Production read-only diagnostic confirmed an unresolved first HTTP 503 with no receipt, no debit and an intact reserve. A scoped authorized retry using the existing native lifecycle was accepted. In PostgreSQL the existing row wrapper implements Mapping iteration (column names), so the worker incorrectly handed the literal `internal_task_id` to its lease claim. No exception was required to reproduce the bug. Reuse positional value access supported by both SQLite tuples/rows and `PostgresRow`; no new database schema, billing, provider routing, configuration, UI or FSM behavior. Preserve existing lease/backoff, receipt checks, original request, privacy checks and settlement. Neither result polling nor admin actions are changed.

## Verification
- `.agents` playbook read through the authorized GitHub connector: systematic-debugging, test-driven-development, verification-before-completion.
- Regression RED: actual `PostgresRow` returned column names; expected task ID, got `internal_task_id`.
- GREEN: 42 focused tests in `test_wan3_happywan_neironych.py` and `test_wan3_prime_lifecycle.py`, including blocked-result-worker retry, same key/body, reservation, timeout receipt recovery, concurrency and PostgreSQL mapping behavior. Existing pytest config warning only. Ruff and diff check passed.
- This local regression exercises the real adapter row object with an isolated fake connection; it is not a full real PostgreSQL system test. Protected PostgreSQL and other required CI checks remain release gates. No unapproved paid generation or physical iPhone test.
- Release: dedicated PR to `tanyapi`, no direct push to production, existing branch protection and auto-deploy; verify exact SHA and backend health. Revert via a narrowly scoped PR if necessary. Track all-model retry contract and gaps in #898.
