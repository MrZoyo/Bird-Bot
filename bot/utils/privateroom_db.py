# bot/utils/privateroom_db.py
import discord
import aiosqlite
from datetime import datetime, timedelta
import logging
from typing import Dict, List, Optional, Tuple, Any

from .db_connect import connect_database
from .db_lifecycle import BaseDatabaseManager
from .shop_db import ShopDatabaseManager
from .log_helpers import fmt_channel
from .schema_migrations import (
    SchemaMigration,
    add_column_if_missing,
    apply_schema_migrations,
)


class PrivateRoomDatabaseManager(BaseDatabaseManager):
    def __init__(self, db_path: str):
        self.db_path = db_path

    async def initialize_database(self) -> None:
        """创建私人房间相关的数据库表"""
        async with connect_database(self.db_path) as db:
            # 系统配置表 - 存储 category_id 和商店相关信息
            await db.execute('''
                CREATE TABLE IF NOT EXISTS privateroom_config (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            ''')

            # 私人房间表 - 存储所有私人房间信息
            await db.execute('''
                CREATE TABLE IF NOT EXISTS privateroom_rooms (
                    room_id INTEGER PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    start_date TEXT NOT NULL,
                    end_date TEXT NOT NULL,
                    is_active BOOLEAN DEFAULT 1,
                    renewal_reminder_sent INTEGER DEFAULT 0
                )
            ''')

            # 保存店铺消息位置
            await db.execute('''
                CREATE TABLE IF NOT EXISTS privateroom_shop_messages (
                    channel_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (channel_id, message_id)
                )
            ''')

            await apply_schema_migrations(
                db,
                namespace='privateroom',
                migrations=[
                    SchemaMigration(
                        version=1,
                        description='add renewal reminder flag',
                        migrate=self._migrate_renewal_reminder_flag,
                    ),
                ],
            )

            await db.commit()

    async def _migrate_renewal_reminder_flag(
        self,
        db: aiosqlite.Connection,
    ) -> None:
        await add_column_if_missing(
            db,
            table_name='privateroom_rooms',
            column_name='renewal_reminder_sent',
            column_definition='INTEGER DEFAULT 0',
        )

    async def get_config_value(self, key: str) -> Optional[str]:
        """从配置表中获取一个值"""
        async with connect_database(self.db_path) as db:
            cursor = await db.execute('SELECT value FROM privateroom_config WHERE key = ?', (key,))
            result = await cursor.fetchone()
            return result[0] if result else None

    async def set_config_value(self, key: str, value: str) -> None:
        """设置配置表中的值"""
        async with connect_database(self.db_path) as db:
            await db.execute('''
                INSERT INTO privateroom_config (key, value) 
                VALUES (?, ?) 
                ON CONFLICT(key) DO UPDATE SET value = ?
            ''', (key, value, value))
            await db.commit()

    async def get_category_id(self) -> Optional[int]:
        """获取私人房间分类ID"""
        category_id = await self.get_config_value('category_id')
        return int(category_id) if category_id else None

    async def set_category_id(self, category_id: int) -> None:
        """设置私人房间分类ID"""
        await self.set_config_value('category_id', str(category_id))

    async def save_shop_message(self, channel_id: int, message_id: int) -> None:
        """保存商店消息信息"""
        current_time = datetime.now().isoformat()
        async with connect_database(self.db_path) as db:
            await db.execute('''
                INSERT INTO privateroom_shop_messages (channel_id, message_id, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(channel_id, message_id) DO UPDATE SET created_at = ?
            ''', (channel_id, message_id, current_time, current_time))
            await db.commit()

    async def get_shop_messages(self) -> List[Tuple[int, int]]:
        """获取所有商店消息"""
        async with connect_database(self.db_path) as db:
            cursor = await db.execute('SELECT channel_id, message_id FROM privateroom_shop_messages')
            return await cursor.fetchall()

    async def delete_shop_messages(self) -> None:
        """删除所有商店消息记录"""
        async with connect_database(self.db_path) as db:
            await db.execute('DELETE FROM privateroom_shop_messages')
            await db.commit()

    async def create_room(self, room_id: int, user_id: int,
                          start_date: datetime, end_date: datetime) -> None:
        """创建新的私人房间记录"""
        async with connect_database(self.db_path) as db:
            await db.execute('''
                INSERT INTO privateroom_rooms 
                (room_id, user_id, start_date, end_date, is_active)
                VALUES (?, ?, ?, ?, 1)
            ''', (room_id, user_id, start_date.isoformat(), end_date.isoformat()))
            await db.commit()

    async def checkout_room(
        self, shop: ShopDatabaseManager, *, room_id: int, user_id: int, start: datetime, end: datetime,
        cost: int, days: int, max_rooms: int, previous_id: int | None, interaction_id: int,
    ) -> None:
        """Commit a new paid term or rebind an existing entitlement to its replacement channel."""
        if self.db_path != shop.db_path or cost < 0:
            raise ValueError("Invalid room checkout")
        async with shop.write_transaction() as db:
            if end <= datetime.now():
                raise ValueError("Room term expired")
            if previous_id is not None:
                # A deleted Discord channel can still have an active paid term.
                # Never reactivate an expired or administratively revoked order.
                if cost:
                    raise ValueError("Room recovery must be free")
                async with db.execute(
                    """UPDATE privateroom_rooms SET room_id=?
                       WHERE room_id=? AND user_id=? AND is_active=1 AND start_date=? AND end_date=?""",
                    (room_id, previous_id, user_id, start.isoformat(), end.isoformat()),
                ) as cursor:
                    if cursor.rowcount != 1:
                        raise ValueError("The original room or term has changed")
                return

            async with db.execute(
                """INSERT INTO privateroom_rooms (room_id, user_id, start_date, end_date, is_active)
                   SELECT ?, ?, ?, ?, 1
                   WHERE NOT EXISTS (SELECT 1 FROM privateroom_rooms WHERE user_id=? AND is_active=1)
                   AND (SELECT COUNT(*) FROM privateroom_rooms WHERE is_active=1) < ?""",
                (room_id, user_id, start.isoformat(), end.isoformat(), user_id, max_rooms),
            ) as cursor:
                if cursor.rowcount != 1:
                    raise ValueError("Room ownership or capacity changed during checkout")
            if cost:
                await shop.apply_balance_change(
                    db, user_id, -cost, "shop", user_id, f"购买私人房间 ({days}天)",
                    idempotency_key=f"room-buy:{interaction_id}",
                )

    async def get_expired_rooms(self) -> List[Dict[str, Any]]:
        """获取所有已过期的活跃房间"""
        now = datetime.now()
        async with connect_database(self.db_path) as db:
            cursor = await db.execute('''
                SELECT room_id, user_id, start_date, end_date
                FROM privateroom_rooms
                WHERE is_active = 1 AND datetime(end_date) <= datetime(?)
            ''', (now.isoformat(),))
            rows = await cursor.fetchall()

            result = []
            for row in rows:
                result.append({
                    'room_id': row[0],
                    'user_id': row[1],
                    'start_date': datetime.fromisoformat(row[2]),
                    'end_date': datetime.fromisoformat(row[3])
                })

            return result

    async def deactivate_room(self, room_id: int) -> None:
        """将房间标记为非活跃（过期）"""
        async with connect_database(self.db_path) as db:
            await db.execute('''
                UPDATE privateroom_rooms 
                SET is_active = 0
                WHERE room_id = ?
            ''', (room_id,))
            await db.commit()

    async def reset_privateroom_system(self) -> None:
        """重置整个私人房间系统（删除所有数据）"""
        async with connect_database(self.db_path) as db:
            await db.execute('DELETE FROM privateroom_config')
            await db.execute('DELETE FROM privateroom_rooms')
            await db.execute('DELETE FROM privateroom_shop_messages')
            await db.commit()

    async def get_active_room_by_user(
        self, user_id: int, *, room_id: int | None = None,
    ) -> Optional[Dict[str, Any]]:
        """获取用户当前活跃的私人房间"""
        async with connect_database(self.db_path) as db:
            cursor = await db.execute('''
                SELECT room_id, user_id, start_date, end_date
                FROM privateroom_rooms
                WHERE user_id = ? AND is_active = 1 AND (? IS NULL OR room_id = ?)
            ''', (user_id, room_id, room_id))
            row = await cursor.fetchone()

            if not row:
                return None

            return {
                'room_id': row[0],
                'user_id': row[1],
                'start_date': datetime.fromisoformat(row[2]),
                'end_date': datetime.fromisoformat(row[3])
            }

    async def get_inactive_valid_room(self, user_id: int) -> Optional[Dict[str, Any]]:
        """Get a user's inactive room that's still within its validity period"""
        now = datetime.now()
        async with connect_database(self.db_path) as db:
            cursor = await db.execute('''
                SELECT room_id, user_id, start_date, end_date
                FROM privateroom_rooms
                WHERE user_id = ? AND is_active = 0 
                AND datetime(end_date) > datetime(?)
                ORDER BY start_date DESC LIMIT 1
            ''', (user_id, now.isoformat()))
            row = await cursor.fetchone()

            if not row:
                return None

            return {
                'room_id': row[0],
                'user_id': row[1],
                'start_date': datetime.fromisoformat(row[2]),
                'end_date': datetime.fromisoformat(row[3])
            }

    async def check_shop_message_exists(self, channel_id: int, message_id: int, bot) -> bool:
        """检查商店消息是否仍存在于Discord中"""
        channel = bot.get_channel(channel_id)
        if not channel:
            return True  # A cache miss is not evidence that the store message was deleted.

        try:
            message = await channel.fetch_message(message_id)
            return message is not None
        except discord.NotFound as exc:
            return exc.code != 10008
        except Exception as e:
            logging.error("Error checking private room shop message %s in %s: %s", message_id, fmt_channel(channel), e)
            return True

    async def remove_shop_message(self, channel_id: int, message_id: int) -> None:
        """从数据库中移除单个商店消息记录"""
        async with connect_database(self.db_path) as db:
            await db.execute(
                'DELETE FROM privateroom_shop_messages WHERE channel_id = ? AND message_id = ?',
                (channel_id, message_id)
            )
            await db.commit()

    async def clean_nonexistent_shop_messages(self, bot) -> int:
        """清理数据库中不再存在于Discord的商店消息

        返回: 被清理的消息数量
        """
        shop_messages = await self.get_shop_messages()
        removed_count = 0

        for channel_id, message_id in shop_messages:
            exists = await self.check_shop_message_exists(channel_id, message_id, bot)
            if not exists:
                await self.remove_shop_message(channel_id, message_id)
                removed_count += 1

        return removed_count

    async def get_active_rooms_count(self) -> int:
        """Get the total count of active private rooms"""
        async with connect_database(self.db_path) as db:
            cursor = await db.execute('SELECT COUNT(*) FROM privateroom_rooms WHERE is_active = 1')
            result = await cursor.fetchone()
            return result[0] if result else 0

    async def get_paginated_active_rooms(self, page: int = 1, items_per_page: int = 10) -> tuple:
        """Get paginated active rooms
        Returns: (rooms, total_count)
        """
        async with connect_database(self.db_path) as db:
            # Get total count first
            cursor = await db.execute(
                'SELECT COUNT(*) FROM privateroom_rooms WHERE is_active = 1'
            )
            total_count = (await cursor.fetchone())[0]

            # Get paginated rooms
            offset = (page - 1) * items_per_page
            cursor = await db.execute('''
                SELECT room_id, user_id, start_date, end_date
                FROM privateroom_rooms
                WHERE is_active = 1
                ORDER BY end_date ASC
                LIMIT ? OFFSET ?
            ''', (items_per_page, offset))

            rooms = await cursor.fetchall()
            return rooms, total_count

    async def renew_room(
        self, shop: ShopDatabaseManager, *, room_id: int, user_id: int,
        previous_end: datetime, new_end: datetime, now: datetime, cost: int,
        days: int, interaction_id: int | None,
    ) -> datetime:
        """Validate the quoted term and persist the renewal and ledger together."""
        if cost < 0 or new_end <= max(now, previous_end) or self.db_path != shop.db_path:
            raise ValueError("Invalid renewal terms or database")
        async with shop.write_transaction() as db:
            async with db.execute(
                "SELECT end_date FROM privateroom_rooms WHERE room_id=? AND user_id=? AND is_active=1",
                (room_id, user_id),
            ) as cursor:
                row = await cursor.fetchone()
            if not row or datetime.fromisoformat(row[0]) != previous_end:
                raise ValueError("The quoted room or expiry has changed")
            async with db.execute(
                """UPDATE privateroom_rooms SET end_date=?, renewal_reminder_sent=0
                   WHERE room_id=? AND user_id=? AND is_active=1 AND end_date=?""",
                (new_end.isoformat(), room_id, user_id, row[0]),
            ) as cursor:
                if cursor.rowcount != 1:
                    raise ValueError("Room renewal was not applied")
            async with db.execute(
                "SELECT end_date FROM privateroom_rooms WHERE room_id=? AND user_id=? AND is_active=1",
                (room_id, user_id),
            ) as cursor:
                row = await cursor.fetchone()
            persisted = datetime.fromisoformat(row[0]) if row else None
            if persisted is None or persisted <= max(now, previous_end):
                raise ValueError("Room renewal did not extend the active term")
            if cost:
                await shop.apply_balance_change(
                    db, user_id, -cost, "shop", user_id, f"提前续费私人房间 ({days}天)",
                    idempotency_key=f"room-renew:{interaction_id}" if interaction_id is not None else None,
                )
            return persisted

    async def extend_room_validity(self, room_id: int, new_end_date: datetime) -> Optional[Dict[str, Any]]:
        """延长房间的有效期，并重置续费提醒标志

        Args:
            room_id: 房间ID
            new_end_date: 新的结束日期
        """
        async with connect_database(self.db_path) as db:
            cursor = await db.execute('''
                UPDATE privateroom_rooms
                SET end_date = ?, renewal_reminder_sent = 0
                WHERE room_id = ?
            ''', (new_end_date.isoformat(), room_id))

            if cursor.rowcount == 0:
                await db.commit()
                return None

            cursor = await db.execute('''
                SELECT room_id, user_id, start_date, end_date
                FROM privateroom_rooms
                WHERE room_id = ?
            ''', (room_id,))
            row = await cursor.fetchone()
            await db.commit()

            if not row:
                return None

            return {
                'room_id': row[0],
                'user_id': row[1],
                'start_date': datetime.fromisoformat(row[2]),
                'end_date': datetime.fromisoformat(row[3])
            }

    async def get_rooms_eligible_for_renewal(self, threshold_days: int) -> List[Dict[str, Any]]:
        """获取符合续费提醒条件的房间列表

        Args:
            threshold_days: 续费阈值天数（剩余天数小于等于此值时符合条件）

        Returns:
            符合条件的房间列表，每个房间包含: room_id, user_id, end_date, days_remaining
        """
        try:
            now = datetime.now()
            threshold_date = now + timedelta(days=threshold_days)

            async with connect_database(self.db_path) as db:
                cursor = await db.execute('''
                    SELECT room_id, user_id, end_date
                    FROM privateroom_rooms
                    WHERE is_active = 1
                    AND datetime(end_date) <= datetime(?)
                    AND datetime(end_date) > datetime(?)
                    AND (renewal_reminder_sent IS NULL OR renewal_reminder_sent = 0)
                ''', (threshold_date.isoformat(), now.isoformat()))

                rows = await cursor.fetchall()

                result = []
                for row in rows:
                    end_date = datetime.fromisoformat(row[2])
                    days_remaining = (end_date - now).days

                    result.append({
                        'room_id': row[0],
                        'user_id': row[1],
                        'end_date': end_date,
                        'days_remaining': days_remaining
                    })

                return result
        except Exception as e:
            logging.error(f"Error getting rooms eligible for renewal: {e}", exc_info=True)
            return []

    async def update_renewal_reminder_flag(
        self, room_id: int, sent: bool, *, expected_end: datetime | None = None,
    ) -> None:
        """A delayed DM for the old term must not consume the next term's reminder."""
        expected = expected_end.isoformat() if expected_end else None
        try:
            async with connect_database(self.db_path) as db:
                await db.execute('''
                    UPDATE privateroom_rooms
                    SET renewal_reminder_sent = ?
                    WHERE room_id = ? AND is_active = 1
                      AND (? IS NULL OR julianday(end_date) = julianday(?))
                ''', (1 if sent else 0, room_id, expected, expected))
                await db.commit()
                logging.debug(
                    "Updated renewal_reminder_sent to %s for %s",
                    sent,
                    fmt_channel(room_id),
                )
        except Exception as e:
            logging.error(
                "Error updating renewal reminder flag for %s: %s",
                fmt_channel(room_id),
                e,
                exc_info=True,
            )
            raise

    async def get_user_monthly_voice_seconds(self, user_id: int, year: int, month: int) -> float:
        """Return ``monthly_achievements.time_spent`` (seconds) for a user / month, or 0.

        The achievements schema is owned by AchievementDatabaseManager; this method
        is here so private-room eligibility checks can stay within a single manager
        dependency. Revisit if cross-manager access grows.
        """
        async with connect_database(self.db_path) as db:
            cursor = await db.execute('''
                SELECT time_spent FROM monthly_achievements
                WHERE user_id = ? AND year = ? AND month = ?
            ''', (user_id, year, month))
            result = await cursor.fetchone()
            await cursor.close()

        if result and result[0]:
            return float(result[0])
        return 0.0
