# HappyWan trend and repeat restoration
Root cause: preview-era public repeat deny and manual trend/editor WAN-only routing. Preserve source model/scenario/settings, author prompt private, exact media slots, explicit fixed versus replaceable consent, same provider validation and transaction. No generic launch with missing recipe; no live data or price changes. Backend uses existing curated recipe storage and consent probe; frontend integration follows. Tests and CI required; not deployed.

## Integration
- Existing HappyWan composer is reused in draft-only mode for manual admin publication. The shared slot selector keeps each author-owned item private unless explicitly designated as fixed; replaceable URLs are not copied to the viewer.
- Public cards expose a boolean HappyWan routing marker, never the source model, prompt, or recipe URLs. Deep links and feed repeats load the dedicated server plan and fail closed for absent, disabled, or unsupported recipes.
- A repeat restores duration, aspect ratio, resolution, scenario, and audio, then waits for explicit quote and generate clicks. No balance or provider action occurs on open. No tariff, credit, feature flag, schema, or provider contract changed.
- Local targeted React tests: 31 passed. Local backend fixture tests with real SQLite and image/video storage: 19 passed. Typecheck and changed Python lint passed. Protected CI and production verification still pending. No real generation or publication was performed.
