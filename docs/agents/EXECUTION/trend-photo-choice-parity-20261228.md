# Trend photo choice parity — curated Wan slice (2026-12-28)

Baseline: tanyapi 4a859edc458dd39f3cbea85bf7013496457703c6.
Goal: the same admin photo-choice editor and viewer repeat behavior for Wan 3.0/Prime as already shipped for HappyWan/Prime and Seedance. Igor requested parity for all trend models; generic image/video models are a separate follow-up slice (different recipe and launch contracts). This does not change model routing, prices, balances or existing published recipes.

## Audit / decisions
- The shared draft editor already enumerates exact replaceable ordered image slots; the frontend capability gate and private publication/asset lookup restricted them to HappyWan.
- Reuse the existing private staged asset, atomic recipe publication, signed slot selection, revision and revocation path. The historical happywan_repeat_fields wire name remains for compatibility; no schema migration.
- Only reference/edit image slots are eligible, never fixed images, frames, or other media. Do not silently drop fields or stale choices after changing model or scenario. Clear prior scalar fields on switching the draft model so invalid source anchors cannot block the new recipe.
- Scope excludes changing the model of an already-published recipe. Old trends with no image options retain their settings.
- Both Mini App and Telegram already consume the same curated repeat plan and existing field compiler; the change is at the shared publication and authorized asset seams. No real generation.

## Verification
- Red: new Wan and Wan Prime editor tests reproduced missing Add parameter button on the exact baseline.
- Green: 72 tests in the Wan publisher, manual trend and form suites passed on the isolated checkout. The backend publication/compile/revocation test is extended to all four curated models; the maintained full application CI must verify it.
- Pending: exact PR CI, native auto-merge per repository protection, production exact SHA/health and catalog smoke. Do not report deployed before those pass.
