# Astro public refresh and price catalog hotfix

- Scope: tanyapi branch, no wallet or report-job changes.
- Root cause: applyBootstrap evicted all non-admins from Astro every sync; prices shared the report creation permission.
- Fix: honor signed bootstrap facts capability when refreshing navigation. Catalog only: signed Telegram actor, existing public facts gate, no report creation for non-admins, no billing or config changes.
- Price UI explicitly states purchase is not available and calculations are free.
- Rollback: normal revert PR; public facts feature flag remains available.
- Local verification: 2 backend tests, 32 frontend tests, TypeScript, Ruff, E2E syntax and diff check passed. Browser regression now forces bootstrap refresh while a regular viewer has a calculation open.
- Production gate: required CI, squash auto-merge, deploy, SHA/health/flag verification. No manual deploy.
- Follow-up: paid report lifecycle and billing #722.
