# #898 — native image crash before binding

Scope: Tanya `tanyapi` only. Follow AGENTS.md, primary playbook, .agents systematic debugging/TDD/verification. This is a crash recovery prerequisite, not closure of automatic-retry epic #898.

## Evidence and remedy

The existing native 2.1/3 submit callback persists the deterministic canonical provider UUID in request_data before POST. Normal queue binding updates the row ID after submit. If execution dies between those steps, the local row retains `img_...`; `cleanup_stale_local_generation_tasks` previously failed/refunded it after its existing cutoff, then the watchdog excluded the local task from canonical status polling. Two SQLite database regressions on exact base `83f284bb` reproduced the false failure and credit increase 90→100.

Recognize only the selected runtime model, provider metadata, exact deterministic ID, and the same two task aliases. Rebind the existing pending row with a compare-and-set on owner, local ID, status and unchanged metadata; an existing canonical row (including another owner), invalid UUID/metadata, terminal task, or refund marker must not be rebound/refunded. Ordinary orphan cleanup retains its prior behavior but checks metadata and task identity again at the actual update, preventing a concurrent valid intent from being overwritten. No provider POST, new charge, refund on ambiguous intent, new schema, manual replay, change to timeout or paid test. Canonical existing watchdog polling continues after binding. Conflicting metadata is left for internal reconciliation, not linked to another user's task.

## Verification

- RED: two actual stale native rows incorrectly failed/refunded on original base; a malformed UUID and refund marker initially also violated the requirements.
- GREEN: 65 passed, 12 skipped (isolated PostgreSQL-only runtime suite) across native orphan, original watchdog and native adapter test files. Dedicated real PostgreSQL concurrent watchdog regression added to existing runtime CI suite. This must pass before production confirmation; no local PostgreSQL service available.
- Ruff changed-lines gate and diff check; production CI/deploy/health remain pending. Pre-existing unrelated Ruff F821 in database.py outside changed lines is not touched.
- Remaining #898: persist the exact normalized image request in separate private operation storage before POST, scope/lease/CAS and delayed same-key replay after authenticated 404. This patch does not add crash-durable POST retry or change the overall timeout. No claim that all models are complete.
