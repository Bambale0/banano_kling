# UGC-01 execution ledger — source inventory (partial)

Baseline: `8db30a2f4376643c4160af88d4c8564fd36c4a19` on `tanyapi`. Parent architectural proposal: #840 (draft). No changes to runtime, DB, billing, CI, feature flags or production.

## Evidence and risk
- Existing model authority: `bot/model_capabilities.py`, `bot/model_catalog_service.py`, native static lists in `bot/miniapp.py`, HappyWan configuration in `bot/services/happywan_settings.py`. Do not add a competing runtime registry. JSON snapshot is audit evidence only.
- Static inventory extracted from pinned source: 23 video capability keys, 26 video aliases, 11 image catalogue IDs, 14 video catalogue IDs, 2 HappyWan identities. Counts overlap; not a count of public or operational models. Dynamic extensions and runtime settings still need explicit inspection.
- Browser catalogue is read-only and its availability metadata is not wallet authorization. Keep Web/VK actor boundaries.
- #837 and #838 merged; #839 remains open. Push CI and production reliable deployment for baseline were in progress when inspected. SentinelX docker ps failed with snap home configuration error; no running SHA or production smoke verified.
- Candidate test paths and names in the JSON were checked against pinned source; no tests executed. All pilot rows remain UNKNOWN, with expected support from the architecture/product requirements, not inferred capability flags. No unsupported classification used to hide a gap.

## Next slices
1. Finish model/scenario/surface/role inventory and trace all journeys, including legacy recipes, exact quote/submit and delivery/ACL. Reconcile #839 and dynamic availability.
2. Execute characterized public-seam tests in isolated fixtures; collect precise node IDs/results and browser artifacts, separate production observation from CI. Missing or skipped required tests remain blocking.
3. UGC-02: implement independent base/head expectation validation and fail-closed executed-result verification; negative fixtures for removed HappyWan launch and Seedance clothing choice. Integrate with existing protected regression context only after complete baseline and review; no weakening of existing gates.
4. No schema/API/UI/FSM, provider/payment, rollout or config changes in this slice. Rollback: discard this unmerged documentation branch. Production deploy is not requested by this slice.

## Skills and verification
Read global .agents AGENTS.md/router, test-driven-development and verification-before-completion; project AGENTS.md/README; Bambale0/skills tdd; inspected claw release-hardening and anthropics webapp-testing for later execution. Public seams already specified by UGC backlog. Static checks: extract literal IDs and aliases, ensure alias targets exist, verify candidate test names in pinned files. Full CI, browser, runtime and financial tests not run for this documentation slice. Do not mark UGC-01 or UGC-02 complete.

## UGC-02 — validation foundation (not enabled)

- Resolved #839 merge conflict with #838 in commit 861b0d972a7b0be900964baeb69241241a5b9c30; both changes and ledger entries preserved. New CI pending.
- Added pure validation of complete supported-expectation manifests, no deletion/reclassification/test removal, strict execution SHA, no missing/duplicate/non-passing required results. It cannot certify coverage completeness or authenticity by itself; trusted base, collection of actual runner artifacts and protected integration remain mandatory. No live CI configuration changed.
- Isolated pytest: 17 passed. Initial test-first run failed at import (module absent), not a behavioral red run. Fixtures are synthetic, not evidence that production HappyWan/Seedance journeys passed. Full regression and production smoke not executed for this slice.

## UGC-02 — pytest execution evidence adapter

- Synced UGC branch with tanyapi 3098672a; original inventory remains explicitly pinned to its earlier source revision until refreshed. Seedance #839 synced separately at 214508867f5ab6dbc69aefb2fadd7679f6a3c537; fresh CI required.
- Added opt-in pytest plugin to collect exact node IDs, all three phases, xfail markers and actual checkout SHA. Failed sessions cannot supply passing evidence. No changes to protected workflow or production behavior. The collector alone is not a trusted attestation; base-owned orchestration, browser evidence and review remain necessary.
- Local isolated integration tests on Python 3.13/pytest 9.0.2: 6 passed in 6.72s; compileall passed. Initial red run: 6 failures because plugin absent, not a behavioral red run. Full project tests still require GitHub CI.

- Reviewed exact fixtures for #838/#839 and recorded five additional candidate checks with source SHAs and limitations. HappyWan saved-prompt test opens only happywan; Seedance provider-order test is seedance_2, not 2.5. Component tests are not full browser journeys. All follow-up evidence remains UNKNOWN until execution on reviewed baseline.

## UGC-02 — CI lint correction and variant coverage

- CI run 48992418366 failed Ruff PLW1510 on subprocess.run; added explicit check=False because the integration test asserts the expected return code (including failure cases). No lint suppression. Previous dependent regression/E2E/Docker jobs skipped, not passed.
- Parametrized the existing HappyWan saved-caption FSM regression for HappyWan and HappyWan Prime; assert quote and launch retain exact model identity. Added validator rejection for nonzero/missing/noninteger session exit code. This closes a validation gap, not proof of actual model execution. Fresh CI required; no production changes.

- Instrumented the existing safe regression job on the draft UGC branch to export actual pytest phase outcomes as a GitHub Actions artifact, including failed sessions. Existing test selection, pipefail, PostgreSQL step and required status aggregation preserved. Artifact is observational until independent trusted validation is installed; no claim of mandatory parity enforcement. Candidate exact HappyWan/Prime IDs recorded as UNKNOWN.

## UGC-02 — browser evidence and verified checkpoint

- #839 merged at 26e658dc; all four required PR gates green. Production deploy was in progress at checkpoint. #846 opened from released code for exact model-specific Seedance 2.0/2.5 tests, test-only diff.
- Recorded actual historical CI job logs (6696/6672 passed, 317 skipped each) and three successful Seedance 2.5 viewport runs at exact checkout SHAs. Artifact metadata verified, not bytes. No skipped tests promoted to verified.
- Browser CI wrapper preserves all 18 original commands, order, native flag and nonzero exit; adds command-level JSONL artifact with actual git SHA. Local bash syntax and two synthetic process tests passed (all commands succeed / failure stops subsequent commands). Browser script-level evidence cannot certify each scenario or protect against tampered PR code. Mandatory parity gate stays disabled until complete reviewed manifest and trusted execution exist.

## UGC-02 — negative expectations

- Extend pure validator to preserve both supported and unsupported expectation polarity. Require the exact denial tests to execute and pass; unknown is not a valid expectation in a complete manifest. No automatic authorization for capability expansion; future explicit changes require independently reviewed policy evolution.
- Local behavioral RED: 3 failed, 6 passed on new tests against prior validator. GREEN: 31 passed (22 existing + 9 new). Synthetic validator tests only, not a real Web/ACL runtime proof. Code/test blob hashes verified against locally tested bytes. Keep follow-up isolated from running #842 CI; no runtime or protected gate activation.

## UGC-02 — fix container checkout ownership

- CI 48995322055 / job 150701407028 failed before any browser command: Git rejected checkout ownership inside Playwright (exit 128). Python and safe regression passed; Docker skipped. No browser evidence for that SHA.
- Reproduced actual ownership error with root-owned temporary Git checkout and unprivileged nobody user (RED exit 128). Scoped per-command safe.directory to CI workspace; compare actual HEAD with mandatory GITHUB_SHA. No global trust change.
- GREEN local checks: bash syntax, all 18 mocked commands recorded at exact SHA, mismatched SHA rejected before command execution, first failing process propagated exit 7 and halted subsequent commands, ordinary Git invocation still rejects foreign ownership. Actual browser execution remains pending CI.
- Integrated previously isolated cross-surface evidence (26 rows / 22 historical nodes) and negative expectation validator (31 local tests previously passed). No production gate bypass or runtime change.

## UGC-02 — join evidence reports (isolated follow-up)

- Pure structural combiner requires both sessions to match independently supplied SHA, nonzero exits rejected, exact ordered browser command list with final success record, distinct browser: namespace, nonempty backend results without duplicates or unsupported outcomes. Preserve not_passed for skipped/xfail cases. The trusted caller still needs to authenticate provenance and supply the independently reviewed command list; a whole browser command is not equivalent to an individual scenario. No gate activation.
- Local isolated pytest: 17 passed in 0.04s. Initial test-first collection failed because module did not yet exist (not behavioral RED). Actual runner artifacts and full CI not verified for this follow-up. Keep in separate branch while #842 checks run.

## UGC-02 — inspect real pytest artifact and correct subtest accounting

- Downloaded actual artifact 16626508795 from successful regression job 150705219395 (run 48997170785). ZIP contains only ugc-pytest-evidence.json; actual checkout SHA 3ca77c896a158f26c2d8a7d60dca09a4e30b6263, session exit 0, 7026 distinct node IDs, 6676 passed / 350 not_passed. GitHub log summary 6710 passed / 317 skipped / 134 subtests passed. Do not equate aggregate counters with per-node evidence. Both HappyWan variant saved-prompt tests and all nine negative expectation tests confirmed in artifact.
- Investigated conservative false negatives: passing unittest subtests emit extra call reports in pytest 9, e.g. HappyWanBillingTests::test_bad_rates_fail_closed. CI uses pytest 9.2.0. Local RED on 9.0.2: 1 failed, 8 passed; passing subtests incorrectly marked not_passed. Fix separates typed SubtestReport from parent phase reports, requires every observed subreport to pass, preserves exact setup/call/teardown requirements and failed-session rejection. GREEN: 9 passed in 11.89s (including passing, failed and skipped unittest subtests). Old pytest without typed reports stays conservative. Full CI on new code not yet run.
- New code is isolated on follow-up branch to avoid interrupting running browser E2E; no required gate disabled. Artifact provenance is still not an independent authorization boundary.

## UGC-02 — verified browser artifact and combined evidence

- Exact previous #842 head 6aeda97e / merge checkout 3ca77c896a158f26c2d8a7d60dca09a4e30b6263 passed all four mandatory CI gates in run 48997170785. Downloaded both ZIPs (backend 16626508795 and browser 16627960082), verified exact checkout SHA, ordered 18 commands and completion record. Local execution of exact combiner blobs (17 tests passed) combined 7044 records: 6694 passed, 350 not_passed, exit 0. No skipped or conservative false-negative record promoted to passed. Structural verification, not proof of independently protected provenance or complete matrix coverage.
- Synchronize with tanyapi f7dcfa30a06b6c695330c1c25fe49299768f4df4 and integrate follow-up combiner and typed subtest accounting. No overlapping changed files with base; fresh CI required. #842 remains draft pending complete reviewed matrix and protected gate.

## UGC-02 — fix Ruff TRY004 and refresh baseline

- Exact CI 49000613439 failed at changed-line Ruff gate: scripts/ci/ugc_combined_evidence.py:23:13 TRY004. Changed invalid backend record type to TypeError; still fails closed. Local RED 1 failed / 17 passed, GREEN 18 passed; exact blob hashes checked. Local Ruff unavailable, fresh full CI required.
- Sync with tanyapi 33279c697e0410bad202d252cca62a9b23f06f67, no overlapping changed files. Previous production f7dcfa30 verified at deploy run 48997582000 (healthy, exact Docker SHA, Mini App and landing HTTP 200). #846 previous full CI passed but strict protection requires refreshed base; sync separately. No production changes or gate bypass.

## UGC-01/02 — integrated image/video evidence and verified corrected collector

- CI run 49001650042 on PR head 9ce7a34a and merge checkout d5f11e683d25e7d028b531f99d30abb88b72d107 passed all four mandatory gates. Downloaded actual artifacts 16628233194 and 16629930190. Python ZIP has 7077 unique node IDs: 6761 passed, 316 not_passed, exit 0. HappyWanBillingTests::test_bad_rates_fail_closed now recorded as passed; three subtest regression cases passed. Browser ZIP has exact same SHA, all 18 commands exit 0 and complete record. 316 not_passed retained; do not treat as passed. This does not yet authenticate independent gate provenance or prove coverage completeness.
- Integrated 12 image-model rows (10 distinct historical nodes) and 26 video/asset rows (26 distinct historical nodes), both explicitly incomplete with baseline verification UNKNOWN. Refreshed base to 5c19a376d13a620f37b0b004e9a7ed22872c15f5; no overlapping changed files. #846 synchronized separately. Production SHA 33279c697e0410bad202d252cca62a9b23f06f67 verified from deploy run 49000837899; newer base not yet confirmed deployed.

## UGC-01/02 — refresh after Seedance release and HappyWan changes

- #846 merged as 9e05860ef14e0f214965bd15fffa39267084dbf5; deploy run 49008887385 confirms exact deployed/container revision, healthy and live Mini App and landing. Previous #842 run 49006442093 passed four gates. Integrated 44 additional historical rows and gap index (108 rows, 102 distinct nodes, 37 of 40 literal IDs have some scoped evidence; not full parity).
- Refreshed base to 04a823fb692a22c5983d4c33d51051848bfd59c0. Only overlap is tests/test_happywan_telegram_prompt_fragments.py. Preserve current base's quote-before-click, stale-price, material revision and other tests exactly; apply only variant parameterization and exact quote/launch model assertions to current saved-caption test. Prior results at older checkout do not certify new behavior. Fresh CI required. Draft retained, no runtime, financial or schema changes.

## UGC-01/02 — verify the historical index against CI

- #842 head 4a55d3f passed all four gates in run 49096551233. Verified pytest artifact 16669052818 and browser artifact 16669866317 on checkout fb97752ac125b175ac9e08807c1e47e3d2f55cdc using the combiner and ordered command list. 6799 backend nodes passed, 316 remain not_passed, 18 browser commands passed. All 102 previously indexed nodes and four further Kling 4K / HappyWan nodes passed.
- Regression reproduced locally for boolean schema_version. Require integer 1 in base and head. New unittest suite checks invalid versions and consistency of per-model counts, surfaces and node IDs with evidence files. Local result after fix was two passes.
- Historical index remains partial. Model-level evidence cannot certify all scenarios, roles or surfaces. Keep draft and mandatory parity activation pending reviewed baseline and protected execution.

## UGC-01 — remaining literal IDs and publication sync

- #858 checkout 021bd0675182b8c2ba8ee1639a1e040fe5d3fb40, run 49098200463, job 151030168403 finished successfully with 6744 passed. Verified four explicit PASSED lines for Banana 2 Classic, Kling 4K and Veo Lite. These tests are on a separate PR. The combined index has 116 rows and 110 distinct nodes across different executions, with at least one scoped check per literal ID. No claim of one full baseline run or complete feature coverage.
- Preserve all #856 files from tanyapi 1a838145b63ddbfd539e0ba4c3dafa383c5dfa57. Fresh CI required. Gate remains inactive.

## UGC-02 — single-checkout reconciliation after #858

- #858 released at 676ace01 in deploy 49101445947. New base b9479f12 includes #859 and #857, deployed in run 49107827700 with matching container and Mini App revisions, healthy and HTTP 200.
- Reconcile historical test IDs with the current pytest evidence only. Distinguish missing from non-passing results and count shared IDs once. Coverage stays incomplete even if every indexed test passes. No changes to branch protection.
- RED missing reconciliation module. GREEN four new unittest cases and two index checks. Actual pre-sync artifact 16669499001 from CI 49099205113 on a1a92e74 reproduced 106/110 passed with exactly the four #858 nodes missing. New checkout requires fresh CI.

## UGC-02 — first complete run of the indexed subset

- All four checks passed on #842 head 75f6cfd1, run 49112644188. Verified artifacts 16675079617 and 16676666963 against checkout 6d4000c222dad9ef290b6e7412dd58709127daf0. All 110 indexed node IDs passed, none missing or not_passed, covering the 116 historical rows across 40 literal IDs. Backend artifact totals 6810 passed and 316 not_passed. Combined report contains 7144 records including 18 ordered browser commands, successful completion and matching SHA.
- #840 merged at 34a33a29b1d9e27190d52f361f930ff7f1816505. Sync both architecture documents unchanged. New CI needed. Historical subset verification does not resolve unknown role, surface, provider and lifecycle combinations. No protected gate activation or migration.

## UGC-01 — normalize historical keys before manifest review

- Added checks for all five expectation key fields and explicit supported/unsupported values across every source file. RED 26 missing scenarios in cross-surface evidence. Added scenario classifications and renamed expectation to expected. Verified each original record matches after reversing the field rename and excluding the new scenario. No node, scope, polarity or execution changes. GREEN six local checks. Replayed prior artifacts successfully. Fresh CI required.

## UGC-01/02 — catalog contracts and indexed execution checks

- #861 merged at afd10a92 after all four checks. Job 151103213158 in run 49121321758 logged all 29 exact catalog contract nodes as PASSED on ded743ce44280a48fda5a38414c320902e646d1a. The integrated baseline has 145 historical rows (132 supported and 13 unsupported), 139 unique tests and at least two recorded surfaces per identifier. Differing layers are not proof of end-to-end availability.
- Regression reproduced: duplicate node within a single model was accepted and incomplete summaries were printed without blocking CI. Enforce all indexed passes at the end of reconciliation. Keep unrelated skips excluded, allow shared nodes across models and keep full parity status incomplete. RED one failure and four errors. GREEN seven reconciliation checks and two index checks. Before adding #861, replayed real artifacts 16676333552 and 16669499001 with exit codes 0 and 1 respectively. Fresh CI must execute all indexed cases together.
- Branch protection unchanged. The PR-controlled historical subset is not a trusted base/head comparison or approval of the remaining lifecycle journeys.

## UGC-02 — compare against the production branch baseline

- #862 split out the historical subset, HappyWan tests and Git comparison utility. Run 49127779294 passed all checks, including 139 exact PASSED node IDs in job 151123674160. Merged at d61da2be.
- The lint job reads the comparison script from the PR base or pre-push commit using isolated Python before dependency install. It compares pinned Git objects for the baseline and tested checkout. Missing requirements, changing polarity and replacing tests are rejected. This does not prevent editing the workflow itself. Independent workflow protection and complete lifecycle review remain open.
- Local comparison accepted 145 matching keys and rejected an isolated Git tree removing the HappyWan Prime launch requirement, its test file and matching index reference. Workflow regression cases RED 11 failures, GREEN 3 tests. All 24 shell result checks passed across lint, backend and browser outputs. Require successful upstream job conclusions and successful UGC evidence uploads before downstream jobs.

## UGC-02 — reconcile execution artifacts before building Docker

- Add a read-only job consuming distinct upload IDs from this run. Verify checkout SHA, ordered browser commands, successful completion and all indexed backend nodes before Docker. The aggregate CI status requires this job too. No branch protection changes. The workflow and producer code remain PR-controlled, so this is not independent protection.
- RED missing release verifier and workflow dependency. GREEN 22 local unittest cases across five suites. Prior run 49130664378 artifacts 16683331766 and 16684550531 reproduced 139 indexed passes and 18 browser commands on 909fcc74. Mismatched SHA was rejected. Fresh CI required.

## UGC-02 — recovery, delivery and Seedance access checks

- #863 merged as 8b272532 after all four checks. Run 49140773461, backend job 151165151900 at checkout 5fc5abe54579aee5de37252b2e97612d95716631 verified 36 exact PASSED cases. Compared test blobs to the PR head and integrated checkout. Both HappyWan variants now exercise five Telegram recovery cases and the curated launch HTTP flow. Added existing delivery, role-specific price visibility, Seedance upload, typed references, ownership and pre-debit validation evidence.
- Base comparison preserved 145 keys across 181 proposed obligations, 175 unique nodes. All original cases remain indexed. Historical report from 69714041 failed against the expanded subset as expected. Require current CI before relying on these results. No claim of exhaustive role coverage or independent workflow protection. Production changes in #863 are test-only.
