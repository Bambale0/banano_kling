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

## 2026-12-09 current-base continuation

Base `d60fee0d3fe3a3da0cce8c4a4dc091342aaff734` is confirmed production;
the original PR head `b9276efe5961b71dd9a3463fcf90e5be233ffa48` was merged
locally into an isolated worktree for verification, preserving the existing
#799 terminal, delivery and refund tracing. Historical #797 outcomes remain
one delivered and three terminal provider failures with refunds, as documented
in #799. This PR adds provider and role labels, reason codes and non-billing
metadata only; it must not change routing order or provider wire parameters.

New red experiment: an authenticated KIE acceptance advances route state
between the previous provider metadata read and the generation JSON update.
Checking generation JSON alone can publish the old Neironych receipt. The
metadata CAS now checks the exact route snapshot too, re-reads on mismatch
and preserves delivery keys. Isolated positive/negative provider states,
concurrency simulation and delivery suites: 90 passed; Ruff clean. No paid
call, live debit/refund or live user test. Stage against the freshest protected
tanyapi base only after the independently tracked upload release.

Independent review tightened the PostgreSQL rule: a plain conditional UPDATE
can still see an older MVCC statement snapshot while blocked on an unrelated
row lock. The final implementation locks the generation row first (`FOR
UPDATE`, same order as fallback and refund) and then the route row (`FOR
SHARE`), inside one transaction. SQLite uses `BEGIN IMMEDIATE`. Two real
loopback-only PostgreSQL 16.2 cases exercised both queueing points and
verified that the new KIE receipt and existing delivery metadata prevail.

Known direct KIE routes now persist on either existing authenticated terminal
webhook path even without polling. Missing old routes remain unattributed;
we do not invent provider metadata. Duplicate canonical callbacks leave
identical metadata untouched; no new send, wallet or provider behavior.

Remote Runtime PostgreSQL CI detected a fixture-only missing generation owner
field in the unrouted legacy example. The example now uses the same standard
owned synthetic attachment as the rest of the PostgreSQL suite, with a second
unique task ID. Duplicate persistence is verified with native PG row version
or the isolated SQLite update trigger. Reran the full isolated PostgreSQL 16.2
acceptance matrix: 66 passed; both additional real ordered-lock tests passed.
No production runtime SQL or provider wiring changed in this follow-up.
