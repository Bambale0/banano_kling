# Destination of the Telegram channel «Повторить» button

In the existing private channel-post preview, photo authors can choose
«Повтор в Mini App» (default) or «Повтор в боте». The choice is independent
of rich versus inline placement and available through the existing bot
composer from feed and profile (also when entered from Mini App).
Videos are Mini App only. Already sent posts, legacy links and the separate
text-only sharing actions are not rewritten.

The bot link selects the exact numeric publication ID, rechecks image type,
visibility and blur, and opens the existing private repeat setup without
sending the original result, showing the prompt, attaching the author's
files to the viewer's session, or launching a task. The draft's destination
uses the existing single-winner claim and expires with the draft.
