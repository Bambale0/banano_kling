# Simplify repeat UI (2026-12-22)

Baseline: tanyapi 30b719f803ff2fa63998bb39767c165d68cd9968. Prior #897
already retired the separate downstream authorization switch for retained
root slots; the per-publication grant picker and the feed/profile indicators
remained. Igor requested their removal and no explanatory original/permission
statuses.

- Remove repeat-permission badges from feed and profile cards and previews,
  the additional checkboxes and explanatory block from publication editor,
  and fixed-material labels from repeat composers. Display only actual
  required user uploads, choices, settings, price and the existing action.
- Existing publications preserve their exact available saved grants; no
  background data rewrite, no broadening previously published private
  sources, no change to physical display/hidden prompt, reward attribution
  or chain resolution. Newly explicitly confirmed publications suggest
  eligible own, available slots validated by the existing repeat contract.
  Inherited/private recipes and unsupported scenarios receive no new grant.
  Existing replacement catalogs are exclusive with retained slots; on the
  Mini App, any chosen catalog slot is omitted from automatic retention.
  Text-bot publication uses the same default selection under the existing
  publication lock. Publication remains the explicit user action.
- No migration, financial change, paid tests, or reopening older tasks.
  Existing API fields remain for older clients and server recovery.
- RED: owner default regression missing key; editor regression found
  repeat-permission UI. Focused UI + backend regressions verify no badges,
  default/preserved slot indices, ownership, failed confirmation/refresh,
  replacement slots, and existing chain/payout safeguards.
- Deployment must use protected tanyapi CI; current #901 has failed
  image publication and #902 is queued. Do not start competing deploys.
