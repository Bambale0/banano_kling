# HappyWan in Telegram: launch and quote rules

New standard HappyWan drafts in the private text bot launch when the user
sends the completed text prompt with the required media already saved and
a valid current server quote. The text is the intentional submit action;
the price or maximum reserve accompanies the submission notice. A possible
Telegram-sized incomplete tail, captions, and media-only or settings updates
must never trigger an automatic launch. If the prompt comes before required
media, the user can launch manually once the draft has a valid quote.
Restored result drafts, publication repeats and HappyWan Prime keep explicit
confirmation; Mini App, web, and ordinary Wan 3.0 are unchanged.

For explicit confirmation, prompts, split messages, captions and uploads only update the draft. The
model screen, recovered result and publication repeat get a read-only server
quote automatically when ready; the dashboard describes the exact charge
(or maximum reserve in Auto) before offering «Создать видео». There is no
separate calculate button. Available modes and references, rates, visibility,
and the existing provider lifecycle are unchanged.

Each confirmation binds the displayed quote to the exact draft revision.
Settings/input changes, unfinished uploads, stale price and invalid drafts
cannot start from an old button. A price change renders a fresh quote and
requires a new click. Unknown acceptance still checks the frozen operation
under its original idempotency key and does not create another one. The
changes apply only to HappyWan / HappyWan Prime Telegram entry points, not
Mini App, web, or regular Wan 3.0.

Focused regressions cover materials before/after text, fragmented prompts,
images with captions, protected repeat slots, stale prices and duplicate
taps. No real generation or financial mutation is used for testing.
