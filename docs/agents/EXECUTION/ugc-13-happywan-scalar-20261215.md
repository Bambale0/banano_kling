# UGC-13 — HappyWan scalar trend fields

Baseline: f5dc3a8beaae74fed718898e3adc7a4fdad31e23, PR #880 against tanyapi. Scope: manual curated HappyWan and HappyWan Prime trend publication, private recipe and shared repeat editor, Mini App and Telegram. Legacy photo catalogs retain their storage key and publication fingerprint; scalar bindings are stored privately alongside photos in the existing recipe JSON. No migration, payment change, new provider contract, or public prompt exposure.

Preflight: existing generic scalar editor, shared repeat normalization and browser repeat renderer already exist. Wan publication rejected user_fields; private catalog helper only accepted photo fields; trend hash/slot checks assumed all fields were photos; Telegram only exposed image groups. Reuse shared validation and existing draft state/locking. All four Wan variants now accept scalar fields on manual publication. Existing published private recipe editing remains out of this vertical slice. No feature gate or deployment policy changes.

Verification targets:
- scalar-only and mixed photo/scalar publication, idempotency, privacy, required values, numeric zero/invalid number, unknown keys, same media slots, transactional revision check;
- Telegram callback/input validation, explicit launch and saved choices;
- Mini App required inputs, quote and launch payload;
- CI required gates, exact-SHA deploy and production smoke after merge.

Skills: project AGENTS.md; Bambale0/.agents frontend-ux-audit and tdd. Current status: implementation and regression tests authored; CI and production verification pending. No claim that tests have passed until observed.

First CI (942b8d7): Wan provider/media/lifecycle job passed (457 passed, 15 skipped, 18 subtests); required lint gate rejected two shadowed dataclass field names and one exception-type warning. Corrected these without relaxing lint; extended the same scalar contract to Wan 3.0 and Prime, removed stale UI copy, and added admin-create and repeat coverage. Exact new SHA CI and production smoke still pending.
