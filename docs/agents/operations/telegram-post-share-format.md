# Telegram publication sharing
Baseline: `8b528dc1a5e9933fd7c8142c4f24ba1991cfb1dc` (`tanyapi`).

Published photo/video: **Поделиться → С кнопкой под постом / Без кнопки под постом → Выбрать канал → Предпросмотр → Опубликовать**.
Both options publish the media and editable caption in one post. The first uses the native row underneath.
The second uses a centered pink «Повторить» inside a Telegram Rich Message, never a separate row or message.
Already-prepared caption-link drafts are honored until expiry; earlier chooser buttons follow the new meaning. Mini App actions open the same Telegram workflow.
Copying a link remains separate. Video repeat remains Mini App only; the existing photo destination choice stays.
No post is sent before confirmation, nor retried after an unknown Telegram outcome.
The existing rights checks, original-result-only guard, blur policy and one-shot publish claims stay in place.
No migrations, pricing, generation, or configuration changes.
Verify both media types and formats, channel rights, duplicate confirmations and Mini App entry points before protected release.

Implementation checks: 138 focused backend tests (Telegram Bot API payloads, ownership,
existing attribution, publication and video-media contracts); 19 Mini App component
tests; TypeScript checked. Live channel publication and physical iPhone are separate checks.

## Media preview recovery
Telegram could not read a redirecting /uploads/feed object; preview stopped after
channel selection. The private preview now uploads canonical managed media from
storage and arms confirmation only after persisting Telegram's file ID.
No remote URL is used when posting to the channel. If preview fails, tell the
user nothing was published. No automatic replay of a channel send.

## Video aspect ratio
Pass the video's actual display width and height in private preview and in both
Telegram publication layouts. For a cached Telegram video reported as square
or without dimensions, probe the canonical published file when available.
Re-upload that file only if its dimensions differ; a real square remains square.
No transcoding, padding, or forced aspect ratio.
