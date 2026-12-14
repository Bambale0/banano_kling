# FreeKassa: do not overwrite a completed order or its receipt

Scope: isolated code-only residual of #796, baseline reviewed after #805
(`d60fee0d3fe3a3da0cce8c4a4dc091342aaff734`); rebase after the separately
ordered HappyWan and Seedance releases. #799 already handles merchant IDs,
amount/currency and ambiguous provider responses. This change does not create
orders, alter checkout policies or revise existing receipts.

Two red tests recreated real application behavior with a disposable DB and
signed synthetic webhook requests. A late failed manual lookup relabeled a
concurrently completed order; a duplicate verified callback replaced the
stored attempt ID before the idempotent wallet check. The wallet CAS prevented
double credit but not the misleading status/receipt.

1. Terminal failure from either manual lookup or the reconciler updates
   only the exact pending payment ID it observed, including a null-safe
   comparison. After a lost update, the manual route renders the actual
   stored status. A failed earlier attempt cannot close a new checkout.
2. Bind the attempt ID to the existing winning wallet transaction. Manual
   and reconciler IDs come from checked provider lookup; the webhook ID comes
   from the accepted provider callback (merchant, order and amount are
   signature-checked; the callback's intid is not intrinsically signed).
   Generic callers keep their existing code path and no new provider call is
   needed. A repeated callback gets the existing receipt and no new credits
   or notification. Keep unknown vs pending outcomes intact.
3. A late invoice-creation result can store its attempt ID only if the
   original KASSA order is still pending. If a valid earlier attempt completed
   meanwhile, show the local confirmed state and do not send a new payable
   redirect or query/create again. Pending normal checkout behavior remains.
4. No real payment API calls, invoices, debits, refunds, credential changes
   or historical ledger mutations. Fixtures use mock provider results,
   synthetic signatures, local wallet and local notification store.
5. The release requires a scoped independent review, a fresh base after
   the ongoing partner and trend fixes, exact protected CI and a no-cash smoke.
   This does not add a per-attempt ledger or claim older ambiguous orders resolved.
