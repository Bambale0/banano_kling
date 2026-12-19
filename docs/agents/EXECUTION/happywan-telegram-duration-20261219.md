# HappyWan duration in Telegram

Base tanyapi 5800e06c. The native composer previously left all unrelated buttons visible and requested a number at the end of the dashboard. The repeat picker advertised the generic Wan 30-second limit.

For HappyWan and Prime the duration button now shows the current value and opens a focused picker with shortcuts, Auto and numeric entry (2–45 seconds, shared with the provider contract). Choose duration before sending the prompt for automatic launch. Video editing inherits input length. A selection updates the draft and refreshes the quote when ready, preserving media and prompt. Repeats use the existing slot bindings. No new provider request fields, DB migrations or pricing changes.

Verify using tests/test_happywan_telegram_prompt_fragments.py and the Wan suites. Tests use synthetic Telegram updates and fake quote/launch calls. After autodeploy check the container revision, health and keyboard construction. Roll back via a revert on tanyapi if needed.
