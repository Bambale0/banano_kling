# Hotfix: independent repeat-reference selector

Reported 23:19 Moscow: #903 removed the lower repeat-only media selector along
with permission copy. The author needs to hide all public reference media while
keeping only an uploaded video in the repeat recipe. Showing a video in a post
is not a substitute for selecting it for a repeat.

- Restore compact owner-only "Референсы для повтора" pressed media tiles,
  independent of public visibility and prompt display; clear selection is a
  single action, video is labelled even if its preview frame is unavailable.
- Use separate validated eligible indices from owner detail. Existing default
  selections remain saved; no automatic expansion for published work. Private
  inherited recipes and unsupported modes still fail closed, and no new URL is
  returned to viewers. Catalog replacement slots remain mutually exclusive.
- No changes to author attribution, payment, generation, chain propagation,
  public visibility flags, or downstream permission/status labels.
- Reproduced missing control and missing selectable owner detail test on old
  code. Jest 17 focused passed; exact HappyWan backend video-only publication
  hides both URLs from viewers and stores only video; existing privacy and
  typed video repeat tests passed. Static production build and TypeScript
  passed. Browser fixtures exercise independent selection across widths,
  focus/poll refresh and persisted edit/withdrawal.
- Exact production release and real phone validation still required; no live
  generation/payment or customer publication was performed.

Skills: systematic-debugging, test-driven-development, frontend-ux-audit,
verification-before-completion.
