# HappyWan repeat top-up evidence — 2026-12-14

Baseline: `tanyapi` at `973b3d0933363e2f3981ee1945adec0044252b7a` (PR #868). This is a documentation-only UGC-01 evidence slice. No runtime, payment, database, CI workflow, production configuration or user data changes.

## Evidence

- Added one focused browser observation for HappyWan trend-repeat top-up, sourced from `frontend/miniapp-v0/e2e/wan3-prime.mjs` blob `5eb454bd5b8c57ac0549eb4fe195bedda36559e2` and component blob `c67c60e2d4ab33656ae90c1fb5db0f6eafa1d6e5`.
- Protected CI run [49232411195](https://github.com/Bambale0/banano_kling/actions/runs/49232411195), Mini App browser job `151463612499`, checkout `973b3d0933363e2f3981ee1945adec0044252b7a), logged: “PASS HappyWan repeat opens top-up only by choice and preserves uploaded references”.
- The uploaded `ugc-browser-evidence` artifact (ID `16727292208`) records the enclosing `critical-flows` command as successful; the job log supplies the scenario-level PASS observation.
- CI on `973b3d`: 6,888 backend tests passed, 317 skipped, 369 subtests passed; all 206 currently indexed backend nodes passed across 40 models. The index remains `coverage_complete: false`.
- The changed Jest file `frontend/miniapp-v0/__tests__/happywan-repeat.test.tsx` is listed as source context only. The protected browser workflow does not execute this Jest file; no passing Jest claim is made.
- The evidence is referenced from the UGC index without changing backend node totals (213 historical rows / 206 unique nodes). It is not a real payment or provider-generation attestation.

## Production and protection status

- PR #868 is merged and production currently runs `973b3d0933363e2f3981ee1945adec0044252b7a`. CI and deploy workflows for that SHA succeeded; the bot container is Healthy, and `https://neuromixbot.com/` plus `/mini-app/` returned HTTP 200.
- All 40 model baseline statuses remain UNKNOWN and full UGC coverage is incomplete.
- Independent workflow protection remains unverified: the earlier branch-protection read returned 403 through the GitHub connection. No required check was bypassed and no protection settings were changed.

- Initial PR CI detected that every evidence JSON must carry a `historical_evidence` array. The new browser-only file now supplies an empty array, and the index pins its revised blob SHA. No backend rows were invented to represent a browser observation.
- CI run `49239788233` stopped at this schema check before dependent tests; no backend/browser/Docker gate was bypassed. The corrected branch revision will be rechecked by the full required CI.
