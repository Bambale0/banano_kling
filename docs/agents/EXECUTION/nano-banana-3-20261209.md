# Nano Banana 3 — execution ledger

Baseline: 112a989941672014b805b15c9d2884b041b84c31 (tanyapi).
Provider contract: Bambale0/ooo PR #234; catalog at 684b9dbde98358936700d3e670c7a635289b7767.

## Scope and rollout
Independent model, not an alias or replacement for Nano Banana 2.1. Full Telegram, Mini App, web, feed, trends, history, repeats and Creator integration required. No activation until ordinary and Creator pricing, routing, provider status recovery, refund and delivery paths are verified.

## Slice 1
Native provider reuses the established HTTP/status contract with independent nb3 task namespace, exact model identity, ordered references and durable intent requirement. Legacy nbn IDs are preserved. Missing model or intent fails closed, no substitute provider. One output for initial existing product flow; provider supports up to four, to be handled only after end-to-end billing/output support.
Mocked provider contract tests: generation/edit paths, all qualities and ratios, references, missing catalog/intent, ambiguous submission, result binding. Existing model-focused tests included. Full environment lacks aiogram; no production requests, configuration or deployment.

## Outstanding
- Verify live provider activation and current procurement; do not infer live prices from test fixtures.
- Register independent model and runtime-controlled ordinary and Creator rates; validate admin editing and no default free charge.
- Wire backend tasks, durable polling/recovery, pricing snapshots and delivery; verify DB compatibility.
- Wire Telegram FSM, Mini App and web catalog/forms with user-facing Russian copy.
- Preserve model, references and quality in feed, trends, repeat, history and publication.
- Full regression, browser E2E, CI, provider smoke, protected release and exact production SHA verification.

## Slice 2
Runtime-controlled independent ordinary price cells and Creator overlay; missing/invalid rates close the public catalog. Admin price screen and explicit availability toggle. Canonical model catalog, Telegram FSM and queue, native web submission/recovery, result polling/archive, feed filter, repeat quality, trend creation/run and UI selectors wired. Model availability observed in public Neironych /v1/models (read only). No production debit or configuration changes.
Verification: 206 relevant existing and new tests passed, then 6/6 product-specific tests including real isolated DB task/intent persistence and fourteen ordered references. Independent browser reference count remains configurable; existing default cap 10, permitted upper bound raised to 14. Single output matches the existing standard generation product flow.
