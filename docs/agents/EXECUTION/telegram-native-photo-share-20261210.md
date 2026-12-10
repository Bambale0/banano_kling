# Native Telegram photo post from an owned bot result

The user explicitly taps the result's share button in their private chat. A short-lived, single-use intent holds only the cached Telegram photo ID, a supported image model and the partner code. It is bound to the same Telegram actor and the signed Mini App launch parameter. No upload, published feed entry, private recipe, source reference, recipient, or payment is created. Telegram's prepared-message chooser is a separate user action and asks them where to send. Captions are basic; the button opens the same supported model from a clean starting state. It does not disclose or reuse the original prompt or photo inputs.

This candidate does not send documents or albums as native image posts, and does not retrospectively modify older result keyboards. The original bot must have delivered the image as a Telegram Photo with its result keyboard. If the cached photo isn't accessible, the bot reports that limitation; users can forward the existing file manually without a generated repeat button. Actual Telegram client/channel behavior needs a separately approved test outside mock fixtures.

## Separate direct inline path, not activated by this work

The current production bot reports no inline mode; its explicit webhook allowlist does not include inline_query. The installed library has set_my_settings, but no settings mutation is part of this draft.

1. Add a dedicated inline handler behind a default-off feature flag, taking an opaque owner-bound intent from the same original Photo. Return one InlineQueryResultCachedPhoto with neutral caption and repeat URL, cache_time 0 and is_personal true, only for the matching actor, exact token and active TTL. Unknown/expired/unauthorized queries return no results. A sender's retry is distinct from a recipient clicking the persistent repeat URL.
2. Keep non-owners, other chats, missing or mixed media and draft recipes out of the result. Add a supported chosen-chat selector (including eligible channels) and verify platform/client behavior with an explicitly approved non-customer test. Do not send as the bot to a channel.
3. Deploy the disabled router through protected CI before changing bot settings; independently review that enabling the narrow feature adds inline_query to the existing webhook allowlist without rewriting unrelated settings or dropping pending updates. Enabling globally via Bot API setMySettings requires separate owner permission.
