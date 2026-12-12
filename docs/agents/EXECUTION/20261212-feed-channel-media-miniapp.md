# Open exact feed repeat in Telegram Mini App from channel posts

- Baseline `ebaa25f328e73430f41a5ede7ced82cb1ee5fe6d`. Extend existing confirmed publication of public, unblurred feed photos to already-present Telegram video files. No share action on generation results or private profiles. No downloading new user/provider URLs.
- In both post layouts the URL is `?startapp=remix_<id>_ref_<code>`: the exact repeat opens in Telegram Mini App, retaining referrer and source; no paid generation on link open. Both layouts keep custom caption and existing private preview/authorization. A media-type change or withdrawn post rejects the pending confirmation. Send once; no fallback/resend on uncertain result.
- Fixture coverage for photo/video across both layouts, pre-send authorization, withdrawn/type-changed card, timeout and exact URL. No real channel writes or payment. Existing messages and unrelated chat actions stay compatible. Verify after standard protected deploy.
