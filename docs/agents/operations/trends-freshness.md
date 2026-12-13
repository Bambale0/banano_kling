# Trend showcase: freshness and curated order
Baseline: `875b34e884e714853d3ed1cb4619e68d4ca1e6e6`, tanyapi.

By default, the Mini App Trends screen shows the newest visible approved trends across
categories. New official trends are created and published together. Existing edits and
manual reordering don't affect the global `created_at DESC, id DESC` chronology.
`Актуальные` retains editorial category and placement order; this is not a popularity claim.
A trend present in several categories appears once in the new list. Hidden-only categories,
unapproved/private items, and Pinterest stay excluded, even when an admin previews the list.
The opt-in catalog slice and existing pagination share the same query and sanitizer.
No schema changes and no changes to publication, generation, media, or prices.
