import asyncio
from datetime import datetime, timedelta

from bot.utils.shop_db import ShopDatabaseManager


def test_shop_balance_checkin_makeup_and_embed_state(tmp_path):
    async def scenario():
        db = ShopDatabaseManager(
            str(tmp_path / "shop.db"),
            config={"makeup_checkin_limit_per_month": 2},
        )
        await db.initialize_database()
        try:
            assert await db.get_user_balance(42) == 0
            assert await db.update_user_balance(42, 50) == 50

            assert await db.update_user_balance_with_record(
                user_id=42,
                amount=-10,
                operation_type="purchase",
                operator_id=99,
                note="smoke",
            ) == 40
            assert await db.get_transaction_count(42) == 1
            history = await db.get_transaction_history(42)
            assert history[0][2] == "purchase"
            assert history[0][4] == 40

            today = datetime.now().date().isoformat()
            other = ShopDatabaseManager(db.db_path, config=db.config)
            try:
                # Separate connections must agree on which click earned the reward.
                attempts = await asyncio.gather(
                    db.record_checkin(42, reward=20),
                    other.record_checkin(42, reward=20),
                )
            finally:
                await other.close()
            assert sorted(result["already_checked_in"] for result in attempts) == [False, True]
            assert all(result["last_checkin"] == today and result["balance"] == 60 for result in attempts)
            assert await db.get_transaction_count(42) == 2  # one purchase and one reward
            assert await db.get_today_checkin_count(today) == 1
            assert await db.get_today_first_checkin_user(today) == 42

            month_history = await db.get_checkin_history_by_month(42)
            assert month_history[0][0] == today[:7]
            assert str(datetime.now().day) in month_history[0][1]

            makeup_date = (datetime.now().date() - timedelta(days=1)).isoformat()
            assert await db.add_makeup_record(42, makeup_date) is True
            assert await db.get_makeup_count_this_month(42) == 1
            assert await db.get_remaining_makeup_count(42) == 1

            assert await db.create_checkin_embed_record(10, 18, makeup_date)
            assert await db.create_checkin_embed_record(10, 19, today)
            assert await db.create_checkin_embed_record(10, 20, today)
            embeds = await db.get_active_checkin_embeds()
            assert [embed["message_id"] for embed in embeds] == [20]
            embed_id = embeds[0]["id"]

            assert await db.update_embed_checkin_stats(embed_id, 42) is True
            embeds = await db.get_active_checkin_embeds()
            assert embeds[0]["today_checkin_count"] == 1
            assert embeds[0]["today_first_checkin_user_id"] == 42

            assert await db.create_checkin_embed_record(11, 21, today) is True
            second_embed_id = next(
                embed["id"] for embed in await db.get_active_checkin_embeds()
                if embed["channel_id"] == 11
            )
            assert await db.update_embed_checkin_stats(second_embed_id, 99) is True

            assert await db.reset_daily_embed_stats(
                "2099-01-01",
                embed_id=embed_id,
            ) is True
            embeds = await db.get_active_checkin_embeds()
            first_embed = next(embed for embed in embeds if embed["id"] == embed_id)
            second_embed = next(embed for embed in embeds if embed["id"] == second_embed_id)
            assert first_embed["created_date"] == "2099-01-01"
            assert first_embed["today_checkin_count"] == 0
            assert first_embed["today_first_checkin_user_id"] is None
            assert second_embed["created_date"] == today
            assert second_embed["today_checkin_count"] == 1
            assert second_embed["today_first_checkin_user_id"] == 99

            assert await db.deactivate_checkin_embed(embed_id) is True
            remaining_embeds = await db.get_active_checkin_embeds()
            assert [embed["id"] for embed in remaining_embeds] == [second_embed_id]
        finally:
            await db.close()

    asyncio.run(scenario())


def test_last_makeup_allowance_is_shared_across_connections(tmp_path):
    async def scenario():
        # A configurable limit can exceed the five timestamps in the legacy table.
        config = {"makeup_checkin_limit_per_month": 6}
        first = ShopDatabaseManager(str(tmp_path / "allowance.db"), config)
        second = ShopDatabaseManager(first.db_path, config)
        today = datetime.now().date()
        dates = [(today - timedelta(days=offset)).isoformat() for offset in range(1, 8)]
        try:
            await first.initialize_database()
            await first.update_user_balance(42, 100)
            for day in dates[:5]:
                assert await first.add_makeup_record(42, day)
            results = await asyncio.gather(
                first.makeup_checkin(42, dates[5], cost=50),
                second.makeup_checkin(42, dates[6], cost=50),
            )
            assert sorted(results) == ["no_quota", "recorded"]
            assert await second.get_makeup_count_this_month(42) == 6
            assert await first.get_user_balance(42) == 50
            assert await first.get_transaction_count(42) == 1
        finally:
            await first.close()
            await second.close()

    asyncio.run(scenario())
