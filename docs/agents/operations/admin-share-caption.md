# Editing the Telegram publication caption
Baseline: `875b34e884e714853d3ed1cb4619e68d4ca1e6e6`, tanyapi.

In the private Telegram admin chat use **Текст публикаций → Изменить текст**, then reply
to the bot's prompt with the new caption. Telegram preserves line breaks. The existing
500 UTF-16 limit is checked before updating the same bot setting. Only admins in their
private dialog can save, and only the active prompt can accept the reply. A failed
validation leaves the editor open for retry. Existing `/share_caption set` and reset
remain valid; `/share_caption cancel` closes the editor.

This changes the default caption for new posts/drafts in both formats. Already-sent
messages and existing drafts are not rewritten; per-post editing stays separate.
No migration, security responsibility change, or live caption write during testing.
