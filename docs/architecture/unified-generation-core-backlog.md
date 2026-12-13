# Unified Generation Core — backlog and release plan

Status: PROPOSED. See [architecture specification](unified-generation-core.md).
Scope: tanyapi only. Each ticket is a small vertical slice with proof, review, protected
CI, merge, deployed exact SHA and focused smoke where runtime changed. Do not bulk
rewrite the repo or release half of a supported journey. Dependencies below are blocking,
not estimates. Existing urgent #838/#839 fixes remain independent and must be included
in refreshed baseline.

| ID | Priority | Depends on | Outcome / acceptance |
|---|---|---|---|
| UGC-01 | P0 | none | Inventory and evidence baseline: all model IDs/aliases/scenarios, platform/actor, registry, API/FSM/route, adapter, price config, storage/DB, delivery, trend/repeat/choice support, tests, known gaps. Reconcile #837/#838/#839 and running SHA. Produce machine-readable expected matrix + evidence and explicit unknowns. Read-only. |
| UGC-02 | P0 | 01 | Protected feature parity gate: manifest validation, base/head regressions, required journey coverage, no skipped required rows; negative fixture removing HappyWan launch/Seedance choices must fail. Update AGENTS.md + engineering checklist; verify required contexts/strict protection. |
| UGC-03 | P1 | 01,02 | Extend existing model_capabilities and model_catalog_service, single canonical identity/scenario mapping and capability projections; API DTO snapshot equivalence except approved changes. Cross-surface catalogue/prices/auth tests. No new paid availability. |
| UGC-04 | P1 | 03 | Versioned generation draft/request codec behind current API/FSM. Restore legacy requests exactly (incl auto duration/audio/order); validate required slots; explicit actionable errors. HappyWan saved prompt + duplicate start test, same quote/submit use case. |
| UGC-05 | P1 | 04 | Reference and media policy facade: stable typed slot IDs, canonical asset mapping/ACL, retained refs, validation order. Tests cross-user access, foreign catalog URL, hidden source, expired assets and positional tags. No public ACL expansion. |
| UGC-06 | P1 | 03,04 | Model/provider ports over existing adapters, typed accepted/rejected/unknown, route trace, verified fallback policy. Fake provider contract tests capture exact payload; existing provider transport remains functional. |
| UGC-07 | P0 | 04,06 | Quote/reservation facade over existing billing. PG concurrency, idempotency, same-key-different-payload, stale quote, creator/admin/source seconds, no negative balance; preserve actual tariff rules, no wallet migration. |
| UGC-08 | P0 | 05,06,07 | Durable submit/reconcile/settle transitions with existing task repository; webhook auth/replay/order, crash between reserve/submit/ID persist, unknown timeout no blind fallback, retry exhaustion, exact-once logical debit/refund. Pin original lifecycle for in-flight work. |
| UGC-09 | P1 | 08 | Result archival, history and delivery port; media expiry/missing URL, file-too-large fallback, ambiguous delivery, duplicate callback, multi-output and original link. Real result must remain available when delivery fails. |
| UGC-10 | P1 | 03,04,05,07,09 | Shared generation UX/action builder in Telegram/Mini App. Real callback/HTTP paths, common settings, start readiness, advanced slots, revision/quote invalidation, history/repeat actions. Chromium + WebKit + desktop responsive. |
| UGC-11 | P1 | 05,09 | Common publication/lineage/ACL facade. Public/profile/private scope, moderation, revocation, source IDs, referral attribution, text-only vs rich/inline channel publication. No sharing private generation; destination rights and stale drafts checked. |
| UGC-12 | P1 | 05,11 | Versioned recipe and slot-plan codecs for existing Seedance, Wan/HappyWan, generic and Genjutsu. Legacy fixtures read without destructive writes, prompt preserved and tags composed once, deterministic provider ordering and quote binding. |
| UGC-13 | P1 | 10,12 | Shared personalization schema/editor and asset policy. Create manual/result-based/edit existing trend, choices/custom upload, text/number, save/reopen, user repeat. Verify both Seedance versions and HappyWan; fixed hidden media never exposed; exact slot/ownership checked. |
| UGC-14 | P1 | 08,10,11,13 | First end-to-end canary vertical migration: HappyWan and Seedance 2.0/2.5 prioritized because regressions proven; select first narrow scenario based on 01 evidence, then expand. Full protected tests and controlled smoke, rollback rehearsed, no in-flight reroute. |
| UGC-15 | P1 | 14 | Migrate remaining public photo/video families in reviewed per-family slices (Nano Banana, Seedream, GPT Image, Kling, Grok, Veo, Wan, Genjutsu, others discovered; exact availability from 01, not assumptions). Keep unsupported modes explicit. Each family has complete evidence before flag enablement. |
| UGC-16 | P1 | 14,15 | Platform adapter parity for existing web/VK authorized flows: actor/wallet isolation, native capabilities and consistent links, no synthetic Telegram identity. Preserve platform-only exclusions. Separate authorization/wallet expansion requires distinct ADR. |
| UGC-17 | P2 | 15,16 | Remove duplicate legacy paths only after observed zero dependency, old data/links read tests, in-flight drain/reconciliation and approved cleanup/rollback. Document retained shims and operational runbooks. |
| UGC-18 | P2 | 17 | Evaluate reuse of contracts in KSU/APIX/Нейроныч as separate projects. No shared production DB, secrets, customer data or forced tariff uniformity. Out of scope until separate approval. |

## UGC-01 deliverables and parity baseline format

For each canonical model/scenario/surface/role, inventory actual:
- catalog sources and flags; effective limits and supported materials; config authority;
- launch entry, validation, quote, debit/settlement, provider route/payload, webhook/poll, delivery, history;
- publication actions and scopes; create from result, manual trend, edit existing trend, repeat,
  personalization (image choices, text, custom upload) and sharing; admin/creator pricing;
- test IDs with path, fixture and proof, source SHA; actual observations and gaps.
Statuses VERIFIED / FAIL / UNKNOWN / UNSUPPORTED(reason). VERIFIED needs executed evidence;
production verification separate from CI. Record known failures without setting them to
unsupported. New public model requires supported core journeys before opening. Use
synthetic fixtures; no PII/credentials. Compare equivalent normalized provider payloads,
not just model display name. Legacy raw recipe fixtures retain options/unknown fields.

Example schema (illustrative, not an actual pass report):
```yaml
model: seedance_2_5
scenario: multimodal
surface: miniapp
role: user
feature: trend.repeat.curated_photo_choice
expected: supported
evidence:
  test_id: proposed_test_identifier
  baseline_sha: null
  result: unknown
```
For a supported row, require test collected+run+pass. Missing test, changed expected
status without approved decision, skipped/xfail or missing report fails gate. Explicit
unsupported reason and constraints reviewed separately, no automatic inference from
current code. Include route/config revision and actual test artifacts.

## Ticket template for implementation

Title / scope / excluded scope; user story; dependency IDs; baseline SHA and current
evidence; exact code paths; proposed public seam; migration/compat; financial and ACL
invariants; rollout control; tests RED → GREEN → REFACTOR; negative test cases;
observability; rollback; acceptance checklist; protected PR and exact prod verification.
One ticket may contain smaller PRs if each remains a releasable vertical slice; do not
announce migration complete until all required journeys on target model/surface pass.

## Release gate checklist (per PR)

1. Fresh `origin/tanyapi` head; read AGENTS, applicable playbook and contracts;
   separate worktree; preserve other fixes. Document execution ledger.
2. Reproduce user scenario using public seam before fixing; add regression, not just
   change expectation. For architecture refactor use characterization tests and compare
   legacy/new normalized inputs, amounts, result actions. Verify both surfaces.
3. Targeted backend/frontend, PG concurrency for financial/ACL paths,
   full safe suite, TypeScript/Ruff, production Docker, critical browser E2E,
   parity report. No path skips or excluded tests hiding regressions.
4. Check protected required contexts green for latest head, review security and actual
   change; native squash auto-merge only when eligible. Do not bypass gates.
5. Verify deployment of exact merge SHA and running image, health and static bundle;
   smoke relevant user journey, no paid generation in client channel without approved
   test actor/budget. Inspect structured logs and financial reconciliation.
6. Report verified vs unresolved, release flags and rollback; update docs and ledger.
   Green CI alone does not establish production delivery.
