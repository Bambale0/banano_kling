## 2026-12-11 — Trend reference rejection and Mini App upload diagnostics

- Production baseline `84a42136e3eded0caf7719d6b59db69ffda4f5aa` on protected `tanyapi`. #767 and #817 cover RenderGrid size rejections and upload parsing. JSON fallback already exists. #796 includes #813 and still requires provider-side reconciliation evidence. #816 requires matching the rejected delivery in Prodamus.
- Propagate a typed media-size rejection through the trend route, preserve the existing refund, and correlate parser failures by upload ID with fixed reason labels. No schema or runtime configuration changes. Verify provider and API regressions before protected CI and exact deployed SHA verification.

- Local verification: 112 focused Python tests passed, including refund, provider rejection, multipart telemetry, FreeKassa and Prodamus.
- RenderGrid documents 25 MiB per reference. Managed uploads above that threshold are resized and encoded as WebP for the provider, preserving original files and aspect ratio. Public external URLs keep existing handling. https://rendergrid.io/docs/refs
