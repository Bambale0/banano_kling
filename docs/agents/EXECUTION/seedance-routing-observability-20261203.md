# Seedance routing observability — 2026-12-03

Baseline `ad7c65b4e3a6850afcaac2d98b77142dfe2a57b6` (`tanyapi`), confirmed matching production checkout. Dedicated fix branch.

## Evidence and acceptance

Production logs: 14:07/14:08 MSK tasks were accepted by Neironych on their first attempts, completed, and stored in S3, while shared legacy code logged them as fallback. Earlier 13:17/13:20 MSK requests (four images, 15s, 480p, 9:16) took the KIE compatibility route and were rejected with 422; the original local validation reason was not recorded. 13:00 MSK text request used adaptive, which the Neironych fixed-ratio text contract does not accept. Checked deployed Neironych video_contract.py (duration, ratio, image limit) and local adapter. Do not silently normalize explicit unsupported controls.

Acceptance: distinguish actual primary/fallback/compatibility, persist confirmed provider/request_id/role and safe reason, preserve existing routing decisions, input order, billing, recovery, idempotency, privacy and storage URLs. No new schema, config, UI or price changes. Shared Telegram/Mini App service seam; no paid smoke without explicit authorization. Metadata updates compare old JSON to avoid delivery/refund races. Legacy compact rows have unknown role rather than invented history.

## Implementation and verification

1. Regression test commit `68e04e2fa26b529419273b6226ce5821738beb40` — baseline isolated clone RED: 9 failing assertions, as expected.
2. Implementation `276e3b04bdd5a9f4e14443ed560a59de6dc6447f`, subsequent regressions and legacy-role fix. Existing terminal privacy assertion now requires exact allowlisted safe fields, not private payload; private prompt and media still cleared.
3. Isolated checkout final code `141f13b3d5a585be619667110b0d999ce13eadd2`: 223 passed across routing, adapter, fullstack, edit controls, video editing, frame ratio, multimodal, direct edit suites. Two existing pytest config warnings on older local pytest. Ruff check/format and diff --check passed.
4. Production remains unchanged until protected CI, squash auto-merge, deploy and exact-SHA smoke. Separate PostgreSQL run and live provider generation not yet confirmed. No new paid requests made.

Read repository AGENTS, README, existing routing documentation and execution ledger. Inspected Bambale0/skills, Bambale0/claw and anthropics/skills READMEs; requested standalone skills paths returned 404, so used the repository's explicit evidence-first and TDD/release guidance. Root GH CLI authentication failed; GitHub connector used for writes and clean local clone for tests. Production worktree and customer DB not modified.
