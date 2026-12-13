import asyncio
import logging
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Literal, Optional, Tuple

import aiosqlite

from .db_lifecycle import BaseDatabaseManager
from .schema_migrations import SchemaMigration, add_column_if_missing, apply_schema_migrations


class InsufficientBalance(Exception):
    """A conditional debit failed. The surrounding transaction must roll back."""

    def __init__(self, balance: int):
        self.balance = balance
        super().__init__("Insufficient balance")


class ShopDatabaseManager(BaseDatabaseManager):
    def __init__(self, db_path: str, config: dict = None):
        self.db_path = db_path
        self.config = config or {}
        self.makeup_limit = self.config.get('makeup_checkin_limit_per_month', 3)
        self._persistent_connection: Optional[aiosqlite.Connection] = None
        self._persistent_connection_lock = asyncio.Lock()

    @asynccontextmanager
    async def write_transaction(self) -> AsyncIterator[aiosqlite.Connection]:
        """Serialize short database writes. Let exceptions escape to roll back all changes."""
        async with self._get_persistent_connection_lock():
            db = await self._get_persistent_connection()
            try:
                await self._execute_on_connection(db, 'BEGIN IMMEDIATE')
                yield db
                await db.commit()
            except BaseException:
                await db.rollback()
                raise

    @staticmethod
    async def _execute_on_connection(
        db: aiosqlite.Connection,
        sql: str,
        parameters: Tuple[Any, ...] = (),
    ) -> None:
        cursor = await db.execute(sql, parameters)
        await cursor.close()

    async def _fetchone_on_connection(
        self,
        db: aiosqlite.Connection,
        sql: str,
        parameters: Tuple[Any, ...] = (),
    ) -> Optional[Tuple]:
        cursor = await db.execute(sql, parameters)
        try:
            return await cursor.fetchone()
        finally:
            await cursor.close()

    async def _fetchall_on_connection(
        self,
        db: aiosqlite.Connection,
        sql: str,
        parameters: Tuple[Any, ...] = (),
    ) -> List[Tuple]:
        cursor = await db.execute(sql, parameters)
        try:
            return await cursor.fetchall()
        finally:
            await cursor.close()

    async def _execute_write(self, sql: str, parameters: Tuple[Any, ...] = ()) -> None:
        async with self._get_persistent_connection_lock():
            db = await self._get_persistent_connection()
            try:
                await self._execute_on_connection(db, sql, parameters)
                await db.commit()
            except Exception:
                await db.rollback()
                raise

    async def _fetchone(
        self,
        sql: str,
        parameters: Tuple[Any, ...] = (),
    ) -> Optional[Tuple]:
        async with self._get_persistent_connection_lock():
            db = await self._get_persistent_connection()
            return await self._fetchone_on_connection(db, sql, parameters)

    async def _fetchall(self, sql: str, parameters: Tuple[Any, ...] = ()) -> List[Tuple]:
        async with self._get_persistent_connection_lock():
            db = await self._get_persistent_connection()
            return await self._fetchall_on_connection(db, sql, parameters)

    async def initialize_database(self) -> None:
        """Create necessary shop-related database tables if they don't exist."""
        async with self._get_persistent_connection_lock():
            db = await self._get_persistent_connection()
            try:
                # User balance table
                await self._execute_on_connection(db, '''
                    CREATE TABLE IF NOT EXISTS shop_user_balance (
                        user_id INTEGER PRIMARY KEY,
                        balance INTEGER DEFAULT 0
                    )
                ''')

                # User check-in history table
                await self._execute_on_connection(db, '''
                    CREATE TABLE IF NOT EXISTS shop_user_checkin (
                        user_id INTEGER PRIMARY KEY,
                        last_checkin TEXT,
                        streak INTEGER DEFAULT 0,
                        max_streak INTEGER DEFAULT 0
                    )
                ''')

                # Shop transaction history table
                await self._execute_on_connection(db, '''
                    CREATE TABLE IF NOT EXISTS shop_transactions (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL,
                        timestamp TEXT NOT NULL,
                        operation_type TEXT NOT NULL,
                        amount INTEGER NOT NULL,
                        new_balance INTEGER NOT NULL,
                        operator_id INTEGER NOT NULL,
                        note TEXT
                    )
                ''')

                await apply_schema_migrations(
                    db, 'shop', [SchemaMigration(1, 'add idempotent reward transactions', self._migrate_reward_keys)],
                )

                # Daily check-in records table
                await self._execute_on_connection(db, '''
                    CREATE TABLE IF NOT EXISTS shop_checkin_records (
                        user_id INTEGER NOT NULL,
                        checkin_date TEXT NOT NULL,
                        checkin_timestamp TEXT NOT NULL,
                        is_makeup INTEGER DEFAULT 0,
                        PRIMARY KEY (user_id, checkin_date)
                    )
                ''')

                # Makeup check-in tracking table
                await self._execute_on_connection(db, '''
                    CREATE TABLE IF NOT EXISTS shop_makeup_checkin (
                        user_id INTEGER PRIMARY KEY,
                        makeup_1 TEXT,
                        makeup_2 TEXT,
                        makeup_3 TEXT,
                        makeup_4 TEXT,
                        makeup_5 TEXT
                    )
                ''')

                # Checkin embeds table for managing daily embed panels
                await self._execute_on_connection(db, '''
                    CREATE TABLE IF NOT EXISTS shop_checkin_embeds (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        channel_id INTEGER NOT NULL,
                        message_id INTEGER NOT NULL,
                        created_date TEXT NOT NULL,
                        is_active INTEGER DEFAULT 1,
                        today_checkin_count INTEGER DEFAULT 0,
                        today_first_checkin_user_id INTEGER,
                        UNIQUE (channel_id, created_date)
                    )
                ''')

                await db.commit()
            except Exception:
                await db.rollback()
                raise

    async def _migrate_reward_keys(self, db: aiosqlite.Connection) -> None:
        await add_column_if_missing(db, 'shop_transactions', 'idempotency_key', 'TEXT')
        await db.execute(
            'CREATE UNIQUE INDEX IF NOT EXISTS idx_shop_transaction_key ON shop_transactions(idempotency_key)',
        )

    async def get_user_balance(self, user_id: int) -> int:
        """Get a user's current balance."""
        async with self._get_persistent_connection_lock():
            db = await self._get_persistent_connection()
            try:
                result = await self._fetchone_on_connection(
                    db,
                    'SELECT balance FROM shop_user_balance WHERE user_id = ?',
                    (user_id,),
                )

                if result is None:
                    await self._execute_on_connection(
                        db,
                        'INSERT INTO shop_user_balance (user_id, balance) VALUES (?, ?)',
                        (user_id, 0),
                    )
                    await db.commit()
                    return 0

                return result[0]
            except Exception:
                await db.rollback()
                raise

    async def update_user_balance(self, user_id: int, amount: int) -> int:
        """Update a user's balance by the given amount (positive or negative)."""
        async with self._get_persistent_connection_lock():
            db = await self._get_persistent_connection()
            try:
                await self._execute_on_connection(
                    db,
                    'INSERT OR IGNORE INTO shop_user_balance (user_id, balance) '
                    'VALUES (?, ?)',
                    (user_id, 0),
                )
                await self._execute_on_connection(
                    db,
                    'UPDATE shop_user_balance SET balance = balance + ? '
                    'WHERE user_id = ?',
                    (amount, user_id),
                )
                result = await self._fetchone_on_connection(
                    db,
                    'SELECT balance FROM shop_user_balance WHERE user_id = ?',
                    (user_id,),
                )
                await db.commit()
                return result[0] if result else 0
            except Exception:
                await db.rollback()
                raise

    async def get_checkin_status(self, user_id: int) -> dict:
        """Get a user's check-in status including last check-in date and streaks."""
        result = await self._fetchone(
            'SELECT last_checkin, streak, max_streak '
            'FROM shop_user_checkin WHERE user_id = ?',
            (user_id,),
        )

        if result is None:
            return {
                "last_checkin": None,
                "streak": 0,
                "max_streak": 0
            }
        return {
            "last_checkin": result[0],
            "streak": result[1],
            "max_streak": result[2]
        }

    async def _has_checkin(self, db: aiosqlite.Connection, user_id: int, checkin_date: str) -> bool:
        # The surrounding BEGIN IMMEDIATE serializes this read with the insert,
        # including across managers using different connections.
        return await self._fetchone_on_connection(
            db, "SELECT 1 FROM shop_checkin_records WHERE user_id = ? AND checkin_date = ?",
            (user_id, checkin_date),
        ) is not None

    async def record_checkin(self, user_id: int, *, reward: int | None = None) -> dict:
        """Save the daily check-in and optional reward as one local-day transaction."""
        if reward is not None and reward < 0:
            raise ValueError("Invalid daily reward")
        async with self.write_transaction() as db:
            now = datetime.now()
            today = now.date().isoformat()
            status = await self._fetchone_on_connection(
                db, "SELECT last_checkin, streak, max_streak FROM shop_user_checkin WHERE user_id = ?", (user_id,),
            )
            last, streak, best = status or (None, 0, 0)
            last_date = datetime.fromisoformat(last).date() if last else None
            if last_date == now.date() or await self._has_checkin(db, user_id, today):
                row = await self._fetchone_on_connection(
                    db, "SELECT balance FROM shop_user_balance WHERE user_id = ?", (user_id,),
                )
                return {
                    "already_checked_in": True, "last_checkin": today,
                    "streak": streak, "max_streak": best, "balance": row[0] if row else 0,
                }

            streak = streak + 1 if last_date == now.date() - timedelta(days=1) else 1
            best = max(best, streak)
            await self._execute_on_connection(
                db,
                "INSERT INTO shop_checkin_records (user_id, checkin_date, checkin_timestamp, is_makeup) "
                "VALUES (?, ?, ?, 0)",
                (user_id, today, now.isoformat()),
            )
            await self._execute_on_connection(db, """
                INSERT INTO shop_user_checkin (user_id, last_checkin, streak, max_streak)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    last_checkin = excluded.last_checkin,
                    streak = excluded.streak,
                    max_streak = excluded.max_streak
            """, (user_id, today, streak, best))
            result = {
                "already_checked_in": False, "last_checkin": today,
                "streak": streak, "max_streak": best,
            }
            if reward is not None:
                result["balance"] = await self.apply_balance_change(
                    db, user_id, reward, "checkin", user_id, f"Daily check-in (streak: {streak})",
                    idempotency_key=f"checkin:{user_id}:{today}",
                )
            return result

    async def record_transaction(
        self,
        user_id: int,
        operation_type: str,
        amount: int,
        new_balance: int,
        operator_id: int,
        note: str = None,
    ):
        """Record a balance transaction in the history."""
        timestamp = datetime.now().isoformat()
        await self._execute_write(
            '''
            INSERT INTO shop_transactions
            (user_id, timestamp, operation_type, amount, new_balance, operator_id, note)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ''',
            (user_id, timestamp, operation_type, amount, new_balance, operator_id, note),
        )

    @staticmethod
    async def apply_balance_change(
        db: aiosqlite.Connection,
        user_id: int,
        amount: int,
        operation_type: str,
        operator_id: int,
        note: str | None = None,
        *,
        idempotency_key: str | None = None,
        allow_overdraft: bool = False,
    ) -> int:
        """Write one ledger entry in the caller's transaction.

        The caller must roll back on any error, including InsufficientBalance
        or a duplicate key, so related purchases cannot commit without payment.
        """
        if not db.in_transaction:
            raise RuntimeError("Balance changes require an open transaction")
        await ShopDatabaseManager._execute_on_connection(
            db,
            "INSERT INTO shop_user_balance (user_id, balance) VALUES (?, 0) ON CONFLICT(user_id) DO NOTHING",
            (user_id,),
        )
        async with db.execute(
            "UPDATE shop_user_balance SET balance = balance + ? WHERE user_id = ? AND (? OR balance >= ?)",
            (amount, user_id, allow_overdraft or amount >= 0, -amount),
        ) as cursor:
            changed = cursor.rowcount
        async with db.execute("SELECT balance FROM shop_user_balance WHERE user_id = ?", (user_id,)) as cursor:
            (balance,) = await cursor.fetchone()
        if changed != 1:
            raise InsufficientBalance(balance)
        async with db.execute(
            """INSERT INTO shop_transactions
               (user_id, timestamp, operation_type, amount, new_balance, operator_id, note, idempotency_key)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (user_id, datetime.now().isoformat(), operation_type, amount, balance, operator_id, note, idempotency_key),
        ) as cursor:
            if cursor.rowcount != 1:
                raise RuntimeError("Balance change was not recorded")
        return balance

    async def update_user_balance_with_record(
        self,
        user_id: int,
        amount: int,
        operation_type: str,
        operator_id: int,
        note: str = None,
        *,
        idempotency_key: str | None = None,
    ) -> int:
        """Update balance and history atomically, optionally once per reward key."""
        async with self.write_transaction() as db:
            if idempotency_key is not None:
                previous = await self._fetchone_on_connection(
                    db,
                    'SELECT user_id, amount, operation_type, new_balance FROM shop_transactions WHERE idempotency_key=?',
                    (idempotency_key,),
                )
                if previous:
                    if previous[:3] != (user_id, amount, operation_type):
                        raise ValueError('Reward key reused for a different transaction')
                    return previous[3]
            return await self.apply_balance_change(
                db, user_id, amount, operation_type, operator_id, note,
                idempotency_key=idempotency_key, allow_overdraft=True,
            )

    async def get_transaction_history(
        self,
        user_id: int,
        limit: int = 10,
        offset: int = 0,
        exclude_checkin: bool = False,
    ):
        """Get paginated transaction history for a user."""
        exclude_clause = "AND operation_type != 'checkin'" if exclude_checkin else ""
        return await self._fetchall(
            f'''
            SELECT id, timestamp, operation_type, amount, new_balance, operator_id, note
            FROM shop_transactions
            WHERE user_id = ? {exclude_clause}
            ORDER BY timestamp DESC
            LIMIT ? OFFSET ?
            ''',
            (user_id, limit, offset),
        )

    async def get_transaction_count(
        self,
        user_id: int,
        exclude_checkin: bool = False,
    ):
        """Get the total number of transactions for a user."""
        exclude_clause = "AND operation_type != 'checkin'" if exclude_checkin else ""
        result = await self._fetchone(
            f'''
            SELECT COUNT(*) FROM shop_transactions
            WHERE user_id = ? {exclude_clause}
            ''',
            (user_id,),
        )
        return result[0] if result else 0

    async def get_checkin_history_by_month(self, user_id: int, limit: int = 24):
        """Get check-in history organized by month.

        Returns a list of tuples: [(year-month, [days]), ...]
        Sorted from newest to oldest month.
        """
        results = await self._fetchall(
            '''
            SELECT checkin_date FROM shop_checkin_records
            WHERE user_id = ?
            ORDER BY checkin_date DESC
            ''',
            (user_id,),
        )

        if not results:
            return []

        # Group by month
        monthly_history = defaultdict(list)
        for (date_str,) in results:
            try:
                date_obj = datetime.fromisoformat(date_str)
                year_month = date_obj.strftime('%Y-%m')
                day = date_obj.day

                monthly_history[year_month].append(str(day))
            except (ValueError, TypeError):
                continue

        history_list = [(month, days) for month, days in monthly_history.items()]
        history_list.sort(reverse=True)
        return history_list[:limit]

    async def _makeup_usage(self, db: aiosqlite.Connection, user_id: int, now: datetime) -> tuple[int, str | None]:
        """Count usage by local submission month, independently of the date made up."""
        slots = await self._fetchone_on_connection(
            db,
            "SELECT makeup_1, makeup_2, makeup_3, makeup_4, makeup_5 FROM shop_makeup_checkin WHERE user_id = ?",
            (user_id,),
        ) or (None,) * 5
        month = now.strftime("%Y-%m")
        used = 0
        available = None
        for index, timestamp in enumerate(slots, start=1):
            if timestamp and timestamp[:7] == month:
                used += 1
            elif available is None:
                available = f"makeup_{index}"

        # Older deployments track only five slots. Retain them and use dated
        # records to enforce a configured limit above five without a migration.
        if used == len(slots):
            (count,) = await self._fetchone_on_connection(
                db,
                "SELECT COUNT(*) FROM shop_checkin_records "
                "WHERE user_id = ? AND is_makeup = 1 AND substr(checkin_timestamp, 1, 7) = ?",
                (user_id, month),
            )
            used = max(used, count)
        return used, available

    async def get_makeup_count_this_month(self, user_id: int) -> int:
        async with self._get_persistent_connection_lock():
            db = await self._get_persistent_connection()
            used, _ = await self._makeup_usage(db, user_id, datetime.now())
            return used

    async def get_remaining_makeup_count(self, user_id: int) -> int:
        """Get the remaining makeup check-ins for this month."""
        used_count = await self.get_makeup_count_this_month(user_id)
        return max(0, self.makeup_limit - used_count)

    async def get_first_checkin_date(self, user_id: int) -> Optional[str]:
        """Get the date of user's first check-in (excluding makeup check-ins)."""
        result = await self._fetchone(
            'SELECT checkin_date FROM shop_checkin_records '
            'WHERE user_id = ? AND is_makeup = 0 '
            'ORDER BY checkin_date ASC LIMIT 1',
            (user_id,),
        )
        return result[0] if result else None

    async def find_latest_missed_checkin(
        self,
        user_id: int,
        days_back: int = 180,
    ) -> Optional[str]:
        """Find the latest missed check-in date within the specified days back.

        Returns:
            str: The date string (YYYY-MM-DD) of the latest missed check-in,
            or None if no missed days found.
        """
        first_checkin_str = await self.get_first_checkin_date(user_id)
        if not first_checkin_str:
            return None

        first_checkin_date = datetime.fromisoformat(first_checkin_str).date()
        end_date = datetime.now().date()
        start_date = max(end_date - timedelta(days=days_back), first_checkin_date)

        rows = await self._fetchall(
            'SELECT checkin_date FROM shop_checkin_records '
            'WHERE user_id = ? AND checkin_date >= ? AND checkin_date <= ?',
            (user_id, start_date.isoformat(), end_date.isoformat()),
        )
        checkin_dates = {row[0] for row in rows}

        current_date = end_date - timedelta(days=1)
        while current_date >= start_date:
            date_str = current_date.isoformat()
            if date_str not in checkin_dates:
                return date_str
            current_date -= timedelta(days=1)

        return None

    async def add_makeup_record(self, user_id: int, makeup_date: str) -> bool:
        """Compatibility path for recording historical check-ins without payment."""
        return await self.makeup_checkin(user_id, makeup_date, cost=None) == "recorded"

    async def makeup_checkin(
        self, user_id: int, makeup_date: str, *, cost: int | None,
    ) -> Literal["recorded", "duplicate", "no_quota"]:
        """Confirm the requested date exactly once, including quota, streak and payment."""
        if cost is not None and cost < 0:
            raise ValueError("Invalid makeup cost")
        makeup_date = date.fromisoformat(makeup_date).isoformat()
        async with self.write_transaction() as db:
            now = datetime.now()
            if await self._has_checkin(db, user_id, makeup_date):
                return "duplicate"
            used, slot = await self._makeup_usage(db, user_id, now)
            if used >= self.makeup_limit:
                return "no_quota"

            await self._execute_on_connection(
                db,
                "INSERT INTO shop_checkin_records (user_id, checkin_date, checkin_timestamp, is_makeup) "
                "VALUES (?, ?, ?, 1)",
                (user_id, makeup_date, now.isoformat()),
            )
            if slot is not None:
                await self._execute_on_connection(
                    db,
                    f"INSERT INTO shop_makeup_checkin (user_id, {slot}) VALUES (?, ?) "
                    f"ON CONFLICT(user_id) DO UPDATE SET {slot} = excluded.{slot}",
                    (user_id, now.isoformat()),
                )
            await self._recalculate_checkin_streak_on_connection(db, user_id, today=now.date())
            if cost is not None:
                await self.apply_balance_change(
                    db, user_id, -cost, "makeup_checkin", user_id, f"Makeup check-in for {makeup_date}",
                    idempotency_key=f"makeup:{user_id}:{makeup_date}",
                )
            return "recorded"

    async def recalculate_checkin_streak(self, user_id: int) -> None:
        """Recalculate user's check-in streak after makeup."""
        async with self.write_transaction() as db:
            await self._recalculate_checkin_streak_on_connection(db, user_id)

    async def _recalculate_checkin_streak_on_connection(
        self,
        db: aiosqlite.Connection,
        user_id: int,
        *,
        today: date | None = None,
    ) -> None:
        rows = await self._fetchall_on_connection(
            db, "SELECT checkin_date FROM shop_checkin_records WHERE user_id = ?", (user_id,),
        )
        if not rows:
            return

        # Older stores can have a summary that predates the per-day history.
        # Keep that known check-in and its streak, even when filling an earlier gap.
        saved = await self._fetchone_on_connection(
            db, "SELECT last_checkin, streak, max_streak FROM shop_user_checkin WHERE user_id = ?", (user_id,),
        )
        last, prior_streak, best = saved or (None, 0, 0)
        anchor = datetime.fromisoformat(last).date() if last else None
        dates = {datetime.fromisoformat(row[0]).date() for row in rows}
        if anchor:
            dates.add(anchor)
        previous = None
        streak = 0
        for day in sorted(dates):
            streak = streak + 1 if previous and day - previous == timedelta(days=1) else 1
            if day == anchor:
                streak = max(streak, prior_streak or 0)
            best = max(best or 0, streak)
            previous = day

        if (today or datetime.now().date()) - previous > timedelta(days=1):
            streak = 0
        await self._execute_on_connection(db, """
            INSERT INTO shop_user_checkin (user_id, last_checkin, streak, max_streak)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                last_checkin = excluded.last_checkin,
                streak = excluded.streak,
                max_streak = excluded.max_streak
        """, (user_id, previous.isoformat(), streak, best))

    # === Checkin Embed Management Methods ===

    async def create_checkin_embed_record(
        self,
        channel_id: int,
        message_id: int,
        date_str: str,
    ) -> bool:
        """Keep one active panel per channel, including across day boundaries."""
        try:
            async with self.write_transaction() as db:
                await self._execute_on_connection(db, '''
                    UPDATE shop_checkin_embeds SET is_active = 0
                    WHERE channel_id = ? AND is_active = 1
                ''', (channel_id,))
                await self._execute_on_connection(db, '''
                    DELETE FROM shop_checkin_embeds
                    WHERE channel_id = ? AND created_date = ?
                ''', (channel_id, date_str))

                await self._execute_on_connection(db, '''
                    INSERT INTO shop_checkin_embeds (
                        channel_id, message_id, created_date,
                        is_active, today_checkin_count
                    )
                    VALUES (?, ?, ?, 1, 0)
                ''', (channel_id, message_id, date_str))
            return True
        except Exception as e:
            logging.error(f"Error creating checkin embed record: {e}")
            return False

    async def is_active_checkin_panel(self, channel_id: int, message_id: int) -> bool:
        return bool(await self._fetchone(
            "SELECT 1 FROM shop_checkin_embeds WHERE channel_id = ? AND message_id = ? AND is_active = 1",
            (channel_id, message_id),
        ))

    async def get_active_checkin_embeds(self) -> List[Dict[str, Any]]:
        """Get all active checkin embeds."""
        try:
            rows = await self._fetchall(
                '''
                SELECT
                    id, channel_id, message_id, created_date,
                    today_checkin_count, today_first_checkin_user_id
                FROM shop_checkin_embeds
                WHERE is_active = 1
                '''
            )

            result = []
            for row in rows:
                result.append({
                    'id': row[0],
                    'channel_id': row[1],
                    'message_id': row[2],
                    'created_date': row[3],
                    'today_checkin_count': row[4],
                    'today_first_checkin_user_id': row[5]
                })
            return result
        except Exception as e:
            logging.error(f"Error getting active checkin embeds: {e}")
            return []

    async def deactivate_checkin_embed(self, embed_id: int) -> bool:
        """Deactivate a checkin embed."""
        try:
            await self._execute_write(
                '''
                UPDATE shop_checkin_embeds
                SET is_active = 0
                WHERE id = ?
                ''',
                (embed_id,),
            )
            return True
        except Exception as e:
            logging.error(f"Error deactivating checkin embed: {e}")
            return False

    async def update_embed_checkin_stats(self, embed_id: int, user_id: int) -> bool:
        """Update embed checkin statistics when someone checks in."""
        async with self._get_persistent_connection_lock():
            db = await self._get_persistent_connection()
            try:
                result = await self._fetchone_on_connection(
                    db,
                    '''
                    SELECT today_checkin_count, today_first_checkin_user_id
                    FROM shop_checkin_embeds
                    WHERE id = ?
                    ''',
                    (embed_id,),
                )

                if result:
                    current_count, first_user = result
                    new_count = current_count + 1
                    first_checkin_user = first_user or user_id

                    await self._execute_on_connection(db, '''
                        UPDATE shop_checkin_embeds
                        SET today_checkin_count = ?,
                            today_first_checkin_user_id = ?
                        WHERE id = ?
                    ''', (new_count, first_checkin_user, embed_id))
                    await db.commit()
                    return True

                return False
            except Exception as e:
                await db.rollback()
                logging.error(f"Error updating embed checkin stats: {e}")
                return False

    async def reset_daily_embed_stats(
        self,
        date_str: str,
        *,
        embed_id: Optional[int] = None,
    ) -> bool:
        """Reset daily statistics after one or all active panels are refreshed."""
        try:
            embed_filter = ' AND id = ?' if embed_id is not None else ''
            parameters = (date_str, embed_id) if embed_id is not None else (date_str,)
            await self._execute_write(
                f'''
                UPDATE shop_checkin_embeds
                SET created_date = ?,
                    today_checkin_count = 0,
                    today_first_checkin_user_id = NULL
                WHERE is_active = 1
                {embed_filter}
                ''',
                parameters,
            )
            return True
        except Exception as e:
            logging.error(f"Error resetting daily embed stats: {e}")
            return False

    async def get_today_checkin_count(self, date_str: str) -> int:
        """Get total checkin count for today across all users."""
        try:
            result = await self._fetchone(
                '''
                SELECT COUNT(*) FROM shop_checkin_records
                WHERE checkin_date = ?
                ''',
                (date_str,),
            )
            return result[0] if result else 0
        except Exception as e:
            logging.error(f"Error getting today checkin count: {e}")
            return 0

    async def get_today_first_checkin_user(self, date_str: str) -> Optional[int]:
        """Get the first user who checked in today."""
        try:
            result = await self._fetchone(
                '''
                SELECT user_id FROM shop_checkin_records
                WHERE checkin_date = ?
                ORDER BY checkin_timestamp ASC
                LIMIT 1
                ''',
                (date_str,),
            )
            return result[0] if result else None
        except Exception as e:
            logging.error(f"Error getting today first checkin user: {e}")
            return None
