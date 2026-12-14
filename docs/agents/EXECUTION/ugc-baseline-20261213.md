# Historical UGC baseline for Tanya

Split the existing historical data and HappyWan variant test from #842 to provide an independently addressable base revision. All 139 indexed tests passed on checkout a8ba05c983b303b475f510af94e977a5ade874cb in run 49123967798. The 145 obligations are a subset, not approval of feature parity.

The comparison utility reads exact Git blobs, rejects mismatches with the index and preserves previously required tests and polarity. Run it from the base revision with isolated Python. CI integration follows in #842 once both commits contain the inventory. No runtime, billing or schema changes.

Local RED missing module, GREEN five tests and a 145-key self-comparison. Require normal CI and exact deployment checks.
