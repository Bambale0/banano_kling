# UGC-01 HappyWan Mini App evidence — 2026-12-14

Recorded four exact-model pilot rows from the passing push workflow for production checkout `4c9ebec4897aeaac60e62ed3d82736296a592123`.

- Workflow: [CI run 49354554466](https://github.com/Bambale0/banano_kling/actions/runs/49354554466)
- Browser/Mini App job: `151892332945`; targeted HappyWan Jest suite: 14/14 passed.
- The evidence reconciliation job reported 206/206 indexed tests passed across 40 models, six HappyWan repeat assertions passed, 19 browser commands, and `coverage_complete: false`.
- HappyWan test source blob: `30476d84a2b1b3e7e91a5f0e2866262d1874ca52`.

Rows updated in `docs/architecture/ugc-01-source-inventory.json`:

| Row | Surface/scenario | Model | Exact passing assertion(s) |
| --- | --- | --- | --- |
| 2 | Mini App, published curated photo repeat | `happywan` | `HappyWan happywan viewer selects a named photo option before a fresh quote and explicit launch` |
| 3 | Mini App, published curated photo repeat | `happywan_prime` | `HappyWan happywan_prime viewer selects a named photo option before a fresh quote and explicit launch` |
| 6 | Mini App, repeat recovery | `happywan` | lost submit response does not repost; uncertain result with internal task ID uses read-only status |
| 7 | Mini App, repeat recovery | `happywan_prime` | lost submit response does not repost; uncertain result with internal task ID uses read-only status |

The component tests use mocked API/service responses. They establish the stated UI and request-call behavior only; they do not prove live Telegram interactions, provider execution, payments, storage delivery, or production customer transactions.

The pilot inventory now has six VERIFIED rows and eight UNKNOWN rows. Manual trend rows for both HappyWan models and six Seedance rows remain UNKNOWN. The 40-model baseline statuses remain UNKNOWN, and `coverage_complete` remains `false`. UGC-02 protected Feature Parity Gate activation remains unresolved.
