# UGC-01/02 — HappyWan native transport evidence

## Task

Index the released HappyWan native transport and Web wallet tests in the historical UGC evidence set. Keep the broader feature matrix incomplete until remaining model/surface/role journeys are reviewed and executed.

## Baseline and scope

- Production baseline: `111bb2abf99b5c6598da58417e554ea2eada2198` (`tanyapi`, PR #864).
- Runtime change: none in this evidence update.
- Database, prices, wallet rules, provider credentials and model availability: unchanged by this evidence update.
- Evidence includes mocked provider/transport and synthetic wallet tests. It does not claim paid live generation or full parity.

## Evidence

- CI run `49152561883` passed: `6882 passed, 317 skipped, 957 warnings, 337 subtests passed`.
- The run verified all 175 previously indexed test IDs across 40 model identifiers. Browser E2E, UGC artifact reconciliation and Production Docker checks passed.
- Production deploy run `49152561894` completed for the exact SHA. Container health was healthy; `/health`, site and Mini App returned HTTP 200. Mini App `revision.txt` matched the deployed SHA.
- Added 26 evidence rows from `tests/test_wan3_happywan_neironych.py` and `tests/test_web_happywan.py`. Existing Web wallet settlement rows were retained without duplication.
- The combined historical index now contains 207 rows and 200 unique test IDs. `coverage_complete` remains `false`; all new rows retain `baseline_verification: UNKNOWN`.

## Verification

- Parsed both JSON documents with `python3 -m json.tool`.
- Checked per-model expectation keys for duplicate test IDs and reconciled row/node counts against the gap index.
- Built a temporary local Git tree and ran `scripts/ci/ugc_baseline.py` against the previous checkout: `Preserved 181 UGC requirements across 207 candidate keys`.
- `git diff --check` passed.
- Hosted PR CI is still required for the exact `tanyapi` head before merge.

## Remaining blockers

- Scenario coverage is still incomplete; the feature parity validator correctly rejects incomplete manifests.
- GitHub branch-protection settings could not be inspected with the connected GitHub integration (HTTP 403). No branch-protection settings or required checks were changed.
- Next: continue auditing and executing missing model/surface/role journeys, then verify the protected required context before activating the Feature Parity Gate.
