# bot/utils/role_db.py
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, List, Tuple, Any

from .db_connect import connect_database
from .db_lifecycle import BaseDatabaseManager
from .log_helpers import fmt_user
from .signature_cooldown import (
    DEFAULT_SIGNATURE_COOLDOWN_DAYS,
    DEFAULT_SIGNATURE_MAX_CHANGES,
    normalize_signature_cooldown_days,
)


@dataclass(frozen=True)
class SignatureChange:
    status: str
    signature: str = ""
    remaining: int = 0


class RoleDatabaseManager(BaseDatabaseManager):
    def __init__(self, db_path: str):
        self.db_path = db_path

    async def initialize_database(self) -> None:
        """Create necessary role-related database tables if they don't exist."""
        async with connect_database(self.db_path) as db:
            # Role views tables for different role types
            await db.execute('''
                CREATE TABLE IF NOT EXISTS role_views (
                    message_id TEXT PRIMARY KEY,
                    channel_id TEXT
                )
            ''')
            await db.execute('''
                CREATE TABLE IF NOT EXISTS starsign_views (
                    message_id TEXT PRIMARY KEY,
                    channel_id TEXT
                )
            ''')
            await db.execute('''
                CREATE TABLE IF NOT EXISTS mbti_views (
                    message_id TEXT PRIMARY KEY,
                    channel_id TEXT
                )
            ''')
            await db.execute('''
                CREATE TABLE IF NOT EXISTS gender_views (
                    message_id TEXT PRIMARY KEY,
                    channel_id TEXT
                )
            ''')
            await db.execute('''
                CREATE TABLE IF NOT EXISTS signature_views (
                    message_id TEXT PRIMARY KEY,
                    channel_id TEXT
                )
            ''')
            
            # User signatures table
            await db.execute('''
                CREATE TABLE IF NOT EXISTS user_signatures (
                    user_id INTEGER PRIMARY KEY,
                    signature TEXT,
                    change_time1 TIMESTAMP,
                    change_time2 TIMESTAMP,
                    change_time3 TIMESTAMP,
                    is_disabled BOOLEAN DEFAULT FALSE
                )
            ''')

            await db.commit()

    async def save_role_view(self, message_id: int, channel_id: int, table: str = 'role_views') -> bool:
        """Save a role view message to the database."""
        async with connect_database(self.db_path) as db:
            try:
                await db.execute(f'INSERT INTO {table} (message_id, channel_id) VALUES (?, ?)',
                                 (message_id, channel_id))
                await db.commit()
                return True
            except Exception as e:
                logging.error(f"Error saving role view to {table}: {e}")
                return False

    async def remove_role_view(self, message_id: int, channel_id: int, table: str = 'role_views') -> bool:
        """Remove a role view message from the database."""
        async with connect_database(self.db_path) as db:
            try:
                await db.execute(f'DELETE FROM {table} WHERE message_id = ? AND channel_id = ?',
                                 (message_id, channel_id))
                await db.commit()
                return True
            except Exception as e:
                logging.error(f"Error removing role view from {table}: {e}")
                return False

    async def get_all_role_views(self, table: str = 'role_views') -> List[Tuple[int, int]]:
        """Get all role view messages from the database."""
        async with connect_database(self.db_path) as db:
            try:
                cursor = await db.execute(f'SELECT message_id, channel_id FROM {table}')
                return await cursor.fetchall()
            except Exception as e:
                logging.error(f"Error getting role views from {table}: {e}")
                return []

    async def get_user_achievement_progress(self, user_id: int, achievement_type: str) -> Optional[int]:
        """Get user's progress for a specific achievement type."""
        async with connect_database(self.db_path) as db:
            try:
                if achievement_type in ['checkin_sum', 'checkin_combo']:
                    return await self._get_checkin_progress(user_id, achievement_type)
                else:
                    # Map achievement type to database column
                    column_mapping = {
                        'reaction': 'reaction_count',
                        'message': 'message_count',
                        'time_spent': 'time_spent',
                    }
                    column_name = column_mapping.get(achievement_type, achievement_type)
                    
                    cursor = await db.execute(f"SELECT {column_name} FROM achievements WHERE user_id = ?", (user_id,))
                    result = await cursor.fetchone()
                    
                    if result and result[0] is not None:
                        # Convert time_spent from seconds to minutes if needed
                        if achievement_type == 'time_spent':
                            return result[0] // 60
                        return result[0]
                    return None
            except Exception as e:
                logging.error(
                    "Error getting achievement progress for %s, type %s: %s",
                    fmt_user(user_id),
                    achievement_type,
                    e,
                )
                return None

    async def _get_checkin_progress(self, user_id: int, checkin_type: str) -> Optional[int]:
        """Get user's checkin progress from shop tables."""
        async with connect_database(self.db_path) as db:
            try:
                if checkin_type == 'checkin_sum':
                    cursor = await db.execute("SELECT COUNT(*) FROM shop_checkin_records WHERE user_id = ?", (user_id,))
                    result = await cursor.fetchone()
                    return result[0] if result else 0
                elif checkin_type == 'checkin_combo':
                    cursor = await db.execute("SELECT max_streak FROM shop_user_checkin WHERE user_id = ?", (user_id,))
                    result = await cursor.fetchone()
                    return result[0] if result else 0
                return None
            except Exception as e:
                logging.error(
                    "Error getting checkin progress for %s, type %s: %s",
                    fmt_user(user_id),
                    checkin_type,
                    e,
                )
                return None

    async def check_voice_time_requirement(self, user_id: int, required_time: int) -> Tuple[bool, int]:
        """Check if user meets voice time requirement for signature feature."""
        async with connect_database(self.db_path) as db:
            try:
                cursor = await db.execute(
                    "SELECT time_spent FROM achievements WHERE user_id = ?",
                    (user_id,)
                )
                result = await cursor.fetchone()

                if not result or not result[0]:
                    return False, 0

                # Convert seconds to minutes
                current_time = result[0] // 60
                return current_time >= required_time, current_time
            except Exception as e:
                logging.error("Error checking voice time requirement for %s: %s", fmt_user(user_id), e)
                return False, 0

    # Signature-related methods
    async def get_user_signature(self, user_id: int) -> Optional[Dict[str, Any]]:
        """Get user's signature information."""
        async with connect_database(self.db_path) as db:
            try:
                cursor = await db.execute('''
                    SELECT signature, change_time1, change_time2, change_time3, is_disabled
                    FROM user_signatures 
                    WHERE user_id = ?
                ''', (user_id,))
                result = await cursor.fetchone()
                
                if result:
                    return {
                        'signature': result[0],
                        'change_time1': result[1],
                        'change_time2': result[2],
                        'change_time3': result[3],
                        'is_disabled': result[4]
                    }
                return None
            except Exception as e:
                logging.error("Error getting signature for %s: %s", fmt_user(user_id), e)
                return None

    @staticmethod
    def _available_signature_slots(stamps, now, cooldown_days):
        cutoff = now - timedelta(days=normalize_signature_cooldown_days(cooldown_days))
        available = []
        for slot, stamp in enumerate(stamps, 1):
            try:
                used = datetime.fromisoformat(stamp)
                if used.tzinfo is None:
                    used = used.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                used = datetime.min.replace(tzinfo=timezone.utc)
            if used <= cutoff:
                available.append((used, slot))
        return [slot for _, slot in sorted(available)]

    async def update_user_signature(
        self, user_id: int, signature: str, *, cooldown_days: int = DEFAULT_SIGNATURE_COOLDOWN_DAYS,
    ) -> SignatureChange:
        """Check permission and claim the oldest available slot in one write transaction."""
        try:
            async with connect_database(self.db_path) as db:
                await db.execute('BEGIN IMMEDIATE')
                async with db.execute('''
                    SELECT signature, is_disabled, change_time1, change_time2, change_time3
                    FROM user_signatures WHERE user_id = ?
                ''', (user_id,)) as cursor:
                    row = await cursor.fetchone()
                if row and row[1]:
                    await db.rollback()
                    return SignatureChange('disabled')

                now = datetime.now(timezone.utc)
                stamps = row[2:] if row else [None] * DEFAULT_SIGNATURE_MAX_CHANGES
                slots = self._available_signature_slots(stamps, now, cooldown_days)
                if not slots:
                    await db.rollback()
                    return SignatureChange('cooldown', row[0] or '')

                column = f'change_time{slots[0]}'
                await db.execute(f'''
                    INSERT INTO user_signatures (user_id, signature, {column}, is_disabled)
                    VALUES (?, ?, ?, 0)
                    ON CONFLICT(user_id) DO UPDATE SET
                    signature = excluded.signature, {column} = excluded.{column}
                ''', (user_id, signature, now.isoformat()))
                await db.commit()
                return SignatureChange('saved', signature, len(slots) - 1)
        except Exception:
            logging.exception("Could not save signature for %s", fmt_user(user_id))
            return SignatureChange('failed')

    async def get_signature_remaining_changes(
        self, user_id: int, *, cooldown_days: int = DEFAULT_SIGNATURE_COOLDOWN_DAYS,
    ) -> int:
        data = await self.get_user_signature(user_id) or {}
        stamps = [data.get(f'change_time{i}') for i in range(1, DEFAULT_SIGNATURE_MAX_CHANGES + 1)]
        return len(self._available_signature_slots(stamps, datetime.now(timezone.utc), cooldown_days))

    async def toggle_signature_permission(self, user_id: int, disable: bool) -> bool:
        """Toggle a user's signature permission."""
        async with connect_database(self.db_path) as db:
            try:
                await db.execute('''
                    INSERT INTO user_signatures (user_id, is_disabled)
                    VALUES (?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET is_disabled = ?
                ''', (user_id, disable, disable))
                await db.commit()
                return True
            except Exception as e:
                logging.error("Error toggling signature permission for %s: %s", fmt_user(user_id), e)
                return False

    async def clear_user_signature(self, user_id: int) -> bool:
        """Clear user's signature and change history."""
        async with connect_database(self.db_path) as db:
            try:
                await db.execute('''
                    UPDATE user_signatures
                    SET signature = NULL,
                        change_time1 = NULL,
                        change_time2 = NULL,
                        change_time3 = NULL
                    WHERE user_id = ?
                ''', (user_id,))
                await db.commit()
                return True
            except Exception as e:
                logging.error("Error clearing signature for %s: %s", fmt_user(user_id), e)
                return False
