# UGC-13 — HappyWan scalar trend fields

Baseline: f5dc3a8beaae74fed718898e3adc7a4fdad31e23, PR #880 against tanyapi. Scope: manual curated HappyWan and HappyWan Prime trend publication, private recipe and shared repeat editor, Mini App and Telegram. Legacy photo catalogs retain their storage key and publication fingerprint; scalar bindings are stored privately alongside photos in the existing recipe JSON. No migration, payment change, new provider contract, or public prompt exposure.

Preflight: existing generic scalar editor, shared repeat normalization and browser repeat renderer already exist. Wan publication rejected user_fields; private catalog helper only accepted photo fields; trend hash/slot checks assumed all fields were photos; Telegram only exposed image groups. Reuse shared validation and existing draft state/locking. Standard Wan and editing already-published private recipes are out of this vertical slice. No feature gate or deployment policy changes.

Verification targets:
- scalar-only and mixed photo/scalar publication, idempotency, privacy, required values, numeric zero/invalid number, unknown keys, same media slots, transactional revision check;
- Telegram callback/input validation, explicit launch and saved choices;
- Mini App required inputs, quote and launch payload;
- CI required gates, exact-SHA deploy and production smoke after merge.

Skills: project AGENTS.md; Bambale0/.agents frontend-ux-audit and tdd. Current status: implementation and regression tests authored; CI and production verification pending. No claim that tests have passed until observed.
