# #898 — HappyWan receipt outages must not consume paid attempts

Scope: `tanyapi` only, AGENTS.md/.agents systematic debugging/TDD/verification. Correct the existing same-key native HappyWan recovery engine; no new route, schema, price, billing or user-facing behavior changes.

## Evidence

`_claim` incremented the paid attempts counter before the authenticated receipt GET. A temporary 503 at the status endpoint could exhaust the available POST retry budget even though no repeat POST was sent. A stalled lookup could also exceed its lease, then POST after another worker had recovered the job. Two synthetic SQLite regressions RED reproduced this: counter 1→2 on mere failed GET, stale worker sent third POST despite another worker saving the receipt.

## Fix

Claim a reconciliation lease without consuming attempts. After a successful canonical absence and existing live reference-permission check, acquire an exact still-current lease/attempt CAS immediately before POST; only it increments attempts. Persist outcomes only for the exact same lease/attempt; a superseded claim cannot overwrite state or report its own stale definitive rejection/success. Preserve original UUID, frozen body, existing rejection classification, maximum POST count, backoff and outer lifecycle/reserve ownership. No manual replays of old tasks and no resetting legacy counters. This improves the existing helper only, not a new paid retry mechanism for unsupported providers.

## Verification

- 91 focused tests pass, 17 skips (16 PostgreSQL-only, one environment-only) across native engine, web HappyWan, private references, Telegram photo choices, lifecycle and HTTP paths. Real PostgreSQL concurrent lookup budget regression added to existing Wan Prime CI; must pass before production verification. Initial broader local run hit actual free-space gate; freed only our ignored local .next/npm cache, then reran without changing any guard.
- Ruff changed-lines gate and diff check; production CI/deployment still pending. No live paid test, no physical iPhone claim.
