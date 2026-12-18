# UGC-03/04/05 — first vertical slice: HappyWan contract source

Date: 2026-12-14. Baseline: `094dd2b8539c60b4e9e6aa80af1c8cf9357cad14` (protected `tanyapi`).
Scope: UGC-03 first slice only; existing UGC architecture/backlog from #840.
User requires all supported model features to be inherited rather than reimplemented.

## Preflight
- UGC-01 coverage index remains incomplete (40 literal IDs UNKNOWN, 213 historical rows).
- UGC-02 partial #842 merged; #873 still open at preflight. Do not waive gate or merge this draft before prerequisites and current CI are verified.
- Existing native and browser catalogs already consume happywan_catalog_entries; public access derives from existing tariff/role checks.
- HappyWan has duplicate provider identities across wan3_models, happywan_settings and happywan_contract; UI catalog repeats technical limits from the wire compiler. Keep existing Wan3ModelSpec registry and wire contract authoritative; no new model registry.
- Legacy normalize_video_request rounds duration/ratio and reduces audio references to one. Do not enroll HappyWan in generic legacy dispatch merely by advertising a capability; UGC-04 must first preserve exact semantics.
- Reference ACL/admission stays in existing preview/probe/repeat services. UGC-05 must not use a read-only catalog as authorization.
- No changes to prices, availability, migrations, DB, provider dispatch, public DTO shape, FSM, UI or production. No live paid calls. Existing operational telemetry unchanged; smoke and runtime verification not performed yet.

## Execution
1. Add literal characterization tests at catalog/config and pure provider wire seams (this commit).
2. Make existing model identity and immutable technical constants the source for catalog and validators, preserve exact prior output.
3. Review diff, run isolated and full required CI; record exact SHA/evidence. No claim of RED on existing characterization or GREEN until executed.
4. UGC-03 remaining: reviewed read-only canonical projection in existing model_capabilities/model_catalog_service for all families; retain legacy paid dispatch and alias semantics.
5. UGC-04: versioned request codec + legacy fixture round trips including automatic/source duration, prompt, audio, ordered references and unknown extension fields; integrate existing API/FSM without silently coercing saved data.
6. UGC-05: stable typed slot facade and existing ownership/visibility/retention checks; foreign/catalog/private/expired assets and exact order tested before rollout.
7. UGC-12/13 follow-up acceptance: HappyWan/Prime and Seedance both support shared template field authoring, editing, text/number/date and curated photos, no independent copy.

Acceptance for this slice: identical catalog DTO and model ID, ordering, mode labels, valid provider request limits and duration behavior; closed model remains unavailable for non-admin; no new authorization, dispatch or billing paths. Rollback: revert task branch commits; no schema or data changes.

## Implementation progress
- Characterization and preflight committed first at `338503b5f2d9b90828aa704fad86fb540cce9652`; execution not yet observed.
- Existing `HAPPYWAN_MODELS` supplies canonical IDs/labels and aliases; existing wire contract supplies ordered options, immutable limits and shared duration validation. Settings and catalog consume these rather than duplicating values. Existing public menu mode aliases, availability and billing remain unchanged.
- The general capability registry and legacy normalizer remain unchanged until the broader UGC-03/04 compatibility slice. UGC-05 is not implemented. No CI or production claim.

## Follow-up preflight
- PR #874 head b6b200b6b06e67979f15691829fa64e0a83c50f3: required Python/deployment job 151827965576 failed only on Ruff I001 in happywan_preview.py; base UGC preservation passed. Wan provider/lifecycle and PostgreSQL checks passed. Safe regression and browser gate skipped after lint failure. Correct import order without changing CI.
- Next UGC-03 slice: Seedance 2.5 catalog duplicates the existing model_capabilities registry (scenario names, duration, ratio, resolution, flags and reference limits). Its wire service duplicates the same technical bounds. Derive these from the existing registry, keeping public DTO order, provider-specific validation and access unchanged. Existing first/last geometry rules and admin-only edit permissions remain untouched. Add literal characterization tests first; no claim that they ran yet.

- Characterization + Ruff correction committed at `172c0e805d646892edfbfe300cba15a258d09160`. Seedance 2.5 metadata and service technical bounds now consume `require_video_capability` from existing registry. UI ratio display order is deliberately retained; legacy normalizer registry order, provider payload mapping, prices, user/admin authorization and feature flags unchanged. No new catalogue or dispatch route. Existing indexed tests and evidence documents were not edited.
- New tests cover both model families at real catalogue/config/wire seams. Test execution on new head remains pending; no claim of successful full CI or production rollout.

## Follow-up: shared native catalogue projection
- Head 722ff8e197b5cbc14c0687623de933aa59ea7989: required lint job 151830988608 failed on three RUF012 class attributes in Seedance25Service. Existing UGC baseline preservation passed. HappyWan I001 no longer reported. Fix ClassVar annotations, preserving mutable-set compatibility rather than suppressing lint.
- Native static Seedance 2.0 and both Wan 3.0 entries duplicate registry duration, ratio and reference counts exactly; migrate those to the same catalogue projection as Seedance 2.5. Keep mode aliases, resolution names, labels, config and billing intact. Kling/Grok/Omni have differing surface and technical bounds and are deliberately not mechanically overwritten.
- Add literal characterization at native catalogue seam first. No current head full CI pass yet; no release.

- Test/annotation commit `9a8c31b7db350b93a41191ba548c2e5a8066b0b7`. Native Seedance 2.0, Wan 3.0, Wan 3.0 Prime and dynamic Seedance 2.5 now consume one `video_catalog_options` projection from `model_capabilities.py`. Product mode labels, tariffs, availability and legacy resolver behavior stay separate. No registry entries changed. All old evidence files preserved; new native DTO characterization checks await execution.
