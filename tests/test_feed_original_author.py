"""Public reposts keep their own engagement but cannot acquire prompt royalties."""
import pytest

from bot import database as db


async def publish(owner, key, *, source=None, parent=None):
    await db.add_generation_task(
        owner.id, owner.telegram_id, key, "image", "miniapp_image",
        model="banana_pro", prompt="Test", cost=0, source_feed_gen_id=source,
        parent_generation_id=parent, action_type="repeat" if parent else None,
    )
    await db.complete_video_task(key, f"https://example.com/{key}.png")
    return (await db.share_to_feed(key, owner.id))["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("webhook_first", [False, True])
async def test_repost_chain_rewards_original_once(webhook_first):
    author, middle, publisher, fourth, buyer = [
        await db.get_or_create_user(i) for i in range(510001, 510006)
    ]
    root = await publish(author, "original")
    first = await publish(middle, "first", source=root, parent=root)
    second = await publish(publisher, "second", source=first, parent=first)
    third = await publish(fourth, "third", source=second, parent=second)
    await db.add_generation_task(
        buyer.id, buyer.telegram_id, "purchase", "image", "miniapp_image",
        model="banana_pro", cost=2, source_feed_gen_id=first,
        parent_generation_id=third, action_type="remix",
    )
    if webhook_first:
        await db.complete_video_task("purchase", "https://example.com/result.png")
    await db.credit_feed_prompt_repeat(third, buyer.id, repeat_task_id="purchase", credits_spent=2)
    if not webhook_first:
        await db.complete_video_task("purchase", "https://example.com/result.png")
    await db._credit_feed_repeat_on_webhook_completion("purchase")
    async with db.db_backend.connect(db.DATABASE_PATH) as conn:
        rows = await (await conn.execute(
            "SELECT source_id, author_id FROM prompt_repeat_events WHERE source_type='feed'"
        )).fetchall()
        assert [tuple(row) for row in rows] == [(root, author.id)]
    for user in (author, middle, publisher, fourth):
        balance = (await db.get_partner_overview(user.telegram_id))["prompt_repeat_balance_rub"]
        assert balance > 0 if user == author else balance == 0
    assert not await db.credit_feed_prompt_repeat(
        third, author.id, repeat_task_id="self-repeat", credits_spent=2,
    )


@pytest.mark.asyncio
async def test_parent_only_repeat_and_broken_lineage():
    author, middle, buyer = [await db.get_or_create_user(i) for i in range(520001, 520004)]
    root = await publish(author, "root")
    post = await publish(middle, "child", parent=root)
    assert await db.credit_feed_prompt_repeat(post, buyer.id, repeat_task_id="legacy", credits_spent=2)
    assert (await db.get_partner_overview(author.telegram_id))["prompt_repeat_balance_rub"] > 0
    async with db.db_backend.connect(db.DATABASE_PATH) as conn:
        await conn.execute("UPDATE generation_tasks SET source_feed_gen_id=? WHERE id=?", (post, root))
        await conn.commit()
    assert not await db.credit_feed_prompt_repeat(post, buyer.id, repeat_task_id="cycle", credits_spent=2)


@pytest.mark.asyncio
async def test_webhook_uses_published_entry_when_original_is_unlisted():
    author, middle, buyer = [await db.get_or_create_user(i) for i in range(530001, 530004)]
    root = await publish(author, "original")
    post = await publish(middle, "repost", source=root, parent=root)
    async with db.db_backend.connect(db.DATABASE_PATH) as conn:
        await conn.execute(
            "UPDATE generation_tasks SET is_public_feed=0, is_profile_visible=0 WHERE id=?", (root,)
        )
        await conn.commit()
    await db.add_generation_task(
        buyer.id, buyer.telegram_id, "purchase", "image", "miniapp_image",
        model="banana_pro", cost=2, source_feed_gen_id=root,
        parent_generation_id=post, action_type="remix",
    )
    await db.complete_video_task("purchase", "https://example.com/result.png")
    await db._credit_feed_repeat_on_webhook_completion("purchase")
    assert (await db.get_partner_overview(author.telegram_id))["prompt_repeat_balance_rub"] > 0
    assert (await db.get_partner_overview(middle.telegram_id))["prompt_repeat_balance_rub"] == 0
