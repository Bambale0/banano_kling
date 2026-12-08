# HappyWan Studio — execution ledger

Baseline: 0d9ce04a938a58f302589983e83497f1e05167fb (tanyapi). Draft; not enabled or deployed.
User requirement (2026-12-08): both HappyWan tiers open in reference mode by default; quick mode and expandable professional options; manage via admin. No main/dev changes.

## Provider evidence
- https://kie.ai/happywan
- https://docs.kie.ai/market/happywan/video
- https://docs.kie.ai/market/happywan/video-prime
KIE jobs createTask / recordInfo. Separate model IDs happywan/video and happywan/video-prime. Reference mode explicitly uses reference_task_type=reference; do not silently downgrade to auto or text. Text and keyframe scenarios use auto; edit and extend require exactly one input video and adaptive; edit duration -1. Last-frame-only is valid. Frames and references are mutually exclusive. Limits: 50 images, 10 videos and 10 audio files; video/audio 2–45 seconds each and at most 45 seconds total per type; input video plus output at most 90 seconds; output 2–45 or -1. 480P/720P/1080P, adaptive/21:9/16:9/4:3/1:1/3:4/9:16, MP4/MOV, audio, lastFrameUrl optional. Supplier links expire in 14 days. Standard rates are resolution-specific; Prime bills input and output at separate rates: no WAN3 tariff reuse. Supplier live rates and settlement require verification before release.

## Audit / decisions
Existing WAN3 service, media validation, lifecycle, billing, storage, delivery and Telegram FSM are reusable infrastructure, but hardcoded WAN3 limits, provider IDs and quote logic must not leak into HappyWan. WAN3 lazy transport caches a single non-Prime service, so extending its registry naively is unsafe. Browser catalogue is not itself authorization for paid tasks. Keep HappyWan distinct; use existing authenticated session and wallet gates. Current production path read via SentinelX denied by OS permissions; host is connected. No production files or settings changed.

## User experience
Default on fresh entry/reset for both models: reference mode, quick presentation. Show image/video/audio upload zones and indexed thumbnails, insert Image1/Video1/Audio1 tokens with stable ordering; prompt, resolution, duration, ratio, sound, server-calculated cost. Quick defaults proposed 720P, 5 s, adaptive, sound on; all operational defaults admin-configurable. Professional disclosure shows alternate scenarios, auto duration, format, final-frame output. Preserve explicit scenario on repeat/trend restoration, and never silently discard incompatible inputs; confirm switch. Text only is a separate explicit choice. Support last-frame-only. Edit requires auto duration, edit/extend adaptive. Use existing design tokens, responsive layout and file upload progress; no fake generation progress.

## Release gates
1. Separate request contract and provider IDs, test default reference + explicit other modes.
2. Media admission through owned upload pipeline; probe sizes/dimensions/durations and protect against SSRF, validate role tokens; reuse S3 and callback authentication.
3. Per-tier/per-resolution configurable input/output rates and availability in authenticated admin, fail closed without rates. Immutable quotes; bounded Auto reserve and verified output settlement; no double debit/refund or blind resubmission. Check admin RBAC, audit, defaults and catalog refresh.
4. Mini App + web (where existing authorization permits) + Telegram FSM, repeat/history/trends, real status and delivery. Result including last frame stored durably, heavy Telegram output link fallback.
5. Tests: contract, media validation, quote/settlement, duplicate/reordered callbacks, ambiguous submission, admin authorization, browser mobile/desktop journeys, Telegram FSM, storage and delivery. Test no configured tariff and unchanged WAN3.
6. Admin-only provider smoke for both tiers, actual supplier usage reconciliation, review screenshots, all required CI gates, protected merge to tanyapi and exact SHA production smoke. No public activation or claims until these are complete.

Status: initial contract slice only, no provider submissions, no admin UI/consumer UI wired yet.

## 2026-12-08 — contract and pricing preflight
CI on 80ccf6c failed Ruff I001 and C408; corrected both. Reproduced missing role and empty edit instruction as two failing offline tests; corrected request validation. Added pure immutable standard/Prime quote policy, separate rates, measured duration limits, Auto reservation and refund math, and fail-closed tariff handling. The half-credit rounding and fixed-duration settlement follow the existing WAN3 retail convention; explicit business approval/real provider reconciliation are required before wiring. Offline isolated unittest on SentinelX temporary directory passed 15 tests, no paid requests or production mutations. Runtime lifecycle, media ownership, admin publishing and consumer UI remain release blockers. No claim of production readiness.

## Admin tariff contract slice
Added HappyWan and HappyWan Prime validation to the existing versioned internal admin tariff publisher (no default prices, activation disabled absent configuration). Distinct model keys and rate revisions; all three resolution tariffs required before enabling, reference scenario fixed. Configurable quick defaults. Isolated 20 tests passed. Actual admin GUI, permission end-to-end, user launch fencing, wallet mutation, lifecycle and provider smoke still unverified/unwired. Do not merge.

## Closed administrator preview — 2026-12-08
User requested visible only to admins. Both HappyWan models are advertised only by authenticated admin bootstrap, never public browser catalogue; backend independently fences quote and launch for any non-admin. Reuse durable WAN3 intent/lease/callback/poll/settlement/delivery machinery with distinct provider identities and one-attempt HappyWan transport. Admin test reserve is zero; public rollout remains disabled even if configuration contains public_enabled. Existing owned uploader remains unchanged (15s per clip, existing byte quotas); preview intentionally supports MP4 only, no separate last-frame persistence or public repeat/trend. These limitations are explicit, not full HappyWan feature parity. Real KIE createTask accepted Standard 462f0188ad15078df7bc0bf57c57bb4e and Prime aab385d3d197fe6448258d7577f277af; terminal result and actual cost not yet confirmed. No new paid smoke request. Preserve production gates.

## Mini App admin editor
Separate HappyWan form uses existing NEUROMIX components, reference-first quick mode, PRO scenario disclosure, upload progress and role numbering, supported quality/ratio/duration/audio controls, explicit server preflight and frozen idempotency key on uncertain launch. Defensive frontend admin filter and backend independent authorization. Both models hidden from ordinary users. Mini App-only closed preview; full text Telegram composer, MOV, last-frame artifact and retail rollout remain deferred. Existing Telegram delivery is reused without public repeat/publish buttons.

## Telegram text menu parity
Added both models to authenticated admin Wan and All family menus with separate reference-first FSM, quick/PRO controls, trusted media storage, explicit quote/confirm, frozen idempotency key on uncertain launch and stale-callback fencing. Public menu unchanged. Corrected the failed full regression fixture: overlay HappyWan tariffs into a copy of the real tariff configuration rather than removing unrelated Seedream prices. Added Telegram admin/nonadmin and launch retry tests. Full CI and production verification still required.

## Public paid rollout candidate — 2026-12-08
Baseline deployed 2e5818d6 verified via Docker revision. Production prices for both HappyWan keys absent. Existing versioned publisher validates rates and reloads in-process. Public catalog and launch must use complete enabled tariffs, not hardcoded defaults. Add frozen separate input/output rates to existing quote_json; existing transactional reservation and refunds unchanged; Auto settlement uses accepted rates and caps at reserve. Ordinary users use normal wallet and same editor. Existing public repeat remains fenced. Creator-specific HappyWan discounts not introduced: standard rates apply until separately approved. No initial retail rates invented; activation requires explicit complete rates via existing admin publisher. Full integration/CI/production verification pending.

## Launch visibility and admin UI
HappyWan and Prime are promoted to the first model-picker page and the Wan family in both clients, with 🔥 NEW badges. No Veo/Kling model removed. Added Telegram administrator rate cells (3 Standard, 6 Prime), explicit public enable/disable, atomic write and immediate reload under the existing publisher lock, stale-cell protection and read-back verification. Added tests for paid launch, stale quote, refund, disabled model replay, UI visibility, and rate updates. Prices remain unset in production. No live wallet or tariff mutation.

## Separate HappyWan family
User requests a separate HappyWan tab instead of Veo. Replace Veo tab in Telegram and Mini App, keep underlying Veo models in All/search and existing handlers. HappyWan tab only appears for actors with at least one available model; both models retain fire NEW badges and priority in All. Wan family remains WAN 3.0 only. Added family/visibility regressions. Fix isolated admin AST test dependency namespace (new HappyWan helper imports) and import ordering from prior CI. No tariff activation or provider calls.
