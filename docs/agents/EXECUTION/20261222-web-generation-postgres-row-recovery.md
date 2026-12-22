# #898 — web generation worker and release recovery on PostgreSQL

Scope: `tanyapi` only, .agents systematic debugging/TDD/verification. All supported web generation models use this existing worker. This is a prerequisite for recovery, not a feature flag change or paid retry.

## Evidence

`PostgresRow` implements Mapping iteration (column names). `run_worker_tick` unpacked rows, therefore attempted to claim literal `task_id`/`phase`, not the actual task/phase. `_release_failed` also unpacked the row, addressing literal `task_id` and `account_id` instead of the scoped reserve. Two regression tests using the repository's actual PostgresRow proved both defects. Read-only production count at 12:47 Moscow, 22 Dec: `web_generation_tasks` exists and has no rows. No production edits or replays.

## Change

Read row values by index exactly as the adapter contract and existing surrounding code require. Preserve existing claim, phase, lease, reservation key/idempotency and wallet boundaries. No new generation, flag activation, price, schema or payments. No older tasks manually touched.

## Verification

- Both regression cases RED on old implementation; 63 focused web generation tests green (fence, native, HappyWan, Omni assets, Wan text, Seedream layers, multimedia references) after two targeted changes. Actual PostgresRow with mocked DB/wallet boundaries; no live account/payment.
- Ruff changed-lines gate and diff check; production CI/deploy pending. No physical iPhone claim.
- Still need exact same-key durable paid retry across eligible models and contract-specific handling of unknown acceptance. Do not blanket-retry paid POST.
