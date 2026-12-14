# HappyWan explicit launch evidence — 2026-12-14

Baseline: production `tanyapi` revision `1c2a2fd30f735ce10c9728d797b94db75a1e58b1`. Documentation-only evidence refresh. No runtime, billing, database, CI workflow or production settings changed.

## Verified scope

- Exact parametrized Telegram FSM nodes passed for `happywan` and `happywan_prime`:
  - `tests/test_happywan_telegram_prompt_fragments.py::test_saved_photo_caption_has_explicit_start_and_only_one_launch[happywan]`
  - `tests/test_happywan_telegram_prompt_fragments.py::test_saved_photo_caption_has_explicit_start_and_only_one_launch[happywan_prime]`
- Source test blob: `5e6b7116040f10dbbe56a325fa509df77dea7366`.
- Protected push CI run [49245098581](https://github.com/Bambale0/banano_kling/actions/runs/49245098581), Safe regression job `151501184477`, exact checkout `1c2a2fd30f735ce10c9728d797b94db75a1e58b1`. The job log reports both exact nodes as PASSED.
- Scope: synthetic Telegram FSM quote/runtime and provider capture. Confirms caption prompt/model identity, price before explicit user click, and one launch under concurrent callbacks.
- The scoped evidence does not establish a live provider transaction, production user payment, or full feature parity. Per-model baseline status remains UNKNOWN.

## Matrix effect

- Refreshed the two existing historical evidence rows and marked only these exact source-inventory follow-up candidates VERIFIED with their run/job/source references.
- Removed the obsolete unparameterized candidate ID; it was not a collected pytest node. The exact model-specific IDs remain.
- The historical pytest index remains 213 rows / 206 unique nodes; `coverage_complete` stays false, and all 40 model baseline statuses stay UNKNOWN.
- Required branch contexts remain the four existing CI checks. The independent Feature Parity Gate is still not configured.

## Release evidence

- PR CI and post-merge push CI are required; verify this exact evidence commit's checks and deploy if merged.
- Production was confirmed at the base SHA before work: Healthy container, landing and Mini App HTTP 200.

- Before PR validation, branch synchronized with the latest protected `tanyapi` base, which includes PR #870. The change set remains limited to the four UGC evidence files listed in the PR diff.
