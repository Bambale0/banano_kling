# Admin model change in a published trend

Baseline: tanyapi 0e32e260eada6665edb4c88916466cb60f7343c6.
Goal: admin-only model picker in the existing content editor; card ID, preview,
counters, folder, permissions and reference bindings remain intact. Newly opened
repeats use the selected model and its current tariff. Existing tasks are untouched.

Preflight: /admin/trends/content is the authenticated, revision-checked editor;
the public catalog is redacted. Ordinary image/video trends use stored generation
settings. Wan/HappyWan maintain a private recipe and separately bound slots;
Seedance uses a distinct reference contract. Never reinterpret an incompatible private reference plan, discard media or
silently change output settings. Select compatible combinations and show result
settings. Wan/HappyWan share storage: cross-engine conversion validates pinned
owned media against the target, with no external submission. Genjutsu and system
Pinterest remain separate. Private Seedance is not coerced into Wan storage. No migration or paid call.

1. Add HTTP and component behavior tests.
2. Build server-generated compatible model alternatives from live model catalog,
   preserve reference counts/roles/choices and all supported settings.
3. Save model + settings + private recipe (when relevant) atomically using
   existing revision and audit; log only model IDs and trend ID.
4. Present current model and alternatives in existing editor, refresh catalog.
5. Check backend, frontend and CI; verify exact production release and health.


Progress: API content editor stores the model, settings/version and applicable
private recipe in its existing atomic audit transaction. Public cards carry only
an opaque integer version; old ordinary repeat forms cannot initiate paid runs
after a model change, while earlier idempotent results remain retrievable. Wan
repeat plans already bind model and recipe hash. No price table mutation.

Local verification: 166 focused backend tests passed (admin edits, trend
runner/visibility, private Seedance recipes, Wan and generic photo choices);
105 backend tests rerun after final catalog exclusion; 42 frontend tests across
six suites passed, including model selection and launch marker. Ruff and
git diff --check passed. Production deployment remains gated by CI.

CI follow-up: first full safe suite passed 7,141 tests and failed one
static contract check because the new revision wire key began with
the reserved model-selection prefix. Renamed it to trend_model_version,
keeping the persisted/public model_edit_version and unchanged server-side
generation authority. The unchanged contract test and 105 related tests
now pass; 16 related frontend tests, Ruff and git diff --check pass.
