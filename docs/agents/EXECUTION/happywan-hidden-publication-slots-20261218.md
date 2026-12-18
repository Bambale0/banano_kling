# HappyWan: photo variants for Studio publications with hidden originals

- Baseline: `tanyapi` at `9c55df98`. In Studio → Publish, a group accepts an uploaded option, but the selector is absent when protected or unavailable originals are omitted. The server requires an explicit slot for HappyWan and rejects publication.
- The authenticated task detail now returns only eligible image ordinals from the existing repeat plan. Private prompt and media URLs remain redacted. The editor uses those ordinals, focuses the selector when a choice is missing, and explains when no target exists. It does not expose an original or grant reuse of one. Existing validation under the publication transaction stays authoritative.
- Two regressions failed before the patch (owner task detail and Studio publication). Focused local backend: 35 passed and one PostgreSQL-only test skipped. Full Studio publication Jest suite: 15 passed. No changes to Telegram workflows, storage, schema, billing, or deployments. No live posting, paid generation, or physical iPhone test.
- Roll out via the protected `tanyapi` PR and verify the exact deployed revision.
