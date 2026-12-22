# Hotfix: no automatic fixed source images

Incident after #903: a new publication preselected every validated reference for
the repeat recipe. For a face photo this changes its binding from upload to
fixed; the next visitor sees the author's face rather than their own.
Read-only audit identified 19 published/edited works with fixed photos since
22:10 MSK, including two HappyWan works. The user explicitly approved clearing
those 19 exact observed selections. A single fenced database transaction
committed all 19, retaining every video field, publication, author and balance.

Future publications: eligible choices remain available in the restored #906
selector, but new publication and bot automatic publication both preserve
only previously explicitly saved choices. No automatically fixed media.
Existing intentional selections remain unchanged; an unselected HappyWan
photo slot is upload, selected video slot is fixed. Existing user consent,
payout attribution, actual generation payload contracts and private URL
redaction are not changed. No live paid test or publication.

Reproduced 4 backend regressions with previous default, then 211 focused
backend tests passed and 33 frontend tests passed; the actual synthetic
HappyWan owner test verifies hidden video-only grant and fresh user upload
binding. The existing #906 user-facing selector is unchanged.
