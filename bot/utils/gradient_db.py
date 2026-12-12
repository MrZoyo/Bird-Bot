"""Gradient passes share the shop's existing connection and balance ledger."""

import json
from dataclasses import dataclass
from datetime import datetime

from .shop_db import ShopDatabaseManager


@dataclass(frozen=True)
class GradientPass:
    expires_at: int = 0  # UTC epoch seconds. Zero also marks an unpaid, pending role grant.
    role_ids: frozenset[int] = frozenset()


class GradientDatabase:
    def __init__(self, shop: ShopDatabaseManager, guild_id: int):
        self.shop = shop
        self.guild_id = guild_id

    async def initialize(self) -> None:
        await self.shop.initialize_database()
        await self.shop._execute_write("""
            CREATE TABLE IF NOT EXISTS shop_gradient_passes (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                role_ids TEXT NOT NULL,
                PRIMARY KEY (guild_id, user_id)
            )
        """)

    async def get(self, user_id: int) -> GradientPass:
        row = await self.shop._fetchone(
            "SELECT expires_at, role_ids FROM shop_gradient_passes WHERE guild_id=? AND user_id=?",
            (self.guild_id, user_id),
        )
        return GradientPass(row[0], frozenset(json.loads(row[1]))) if row else GradientPass()

    async def track(self, user_id: int, role_ids: frozenset[int]) -> None:
        """Register cleanup before a Discord write, even if the process exits before payment."""
        await self.shop._execute_write(
            """INSERT INTO shop_gradient_passes (guild_id, user_id, expires_at, role_ids)
               VALUES (?, ?, 0, ?)
               ON CONFLICT(guild_id, user_id) DO UPDATE SET role_ids=excluded.role_ids""",
            (self.guild_id, user_id, json.dumps(sorted(role_ids))),
        )

    async def due(self, now: int) -> list[int]:
        rows = await self.shop._fetchall(
            "SELECT user_id FROM shop_gradient_passes WHERE guild_id=? AND expires_at<=?",
            (self.guild_id, now),
        )
        return [row[0] for row in rows]

    async def clear(self, user_id: int, expires_at: int) -> None:
        await self.shop._execute_write(
            "DELETE FROM shop_gradient_passes WHERE guild_id=? AND user_id=? AND expires_at=?",
            (self.guild_id, user_id, expires_at),
        )

    async def pay(
        self, user_id: int, *, previous_end: int, new_end: int, price: int, note: str, interaction_id: int,
    ) -> int | None:
        """Commit the pass, conditional debit and history together. A stale quote cannot renew."""
        if price <= 0 or new_end <= previous_end:
            raise ValueError("Invalid gradient pass terms")

        async with self.shop._get_persistent_connection_lock():
            db = await self.shop._get_persistent_connection()
            try:
                await db.execute("BEGIN IMMEDIATE")
                async with db.execute(
                    "UPDATE shop_gradient_passes SET expires_at=? WHERE guild_id=? AND user_id=? AND expires_at=?",
                    (new_end, self.guild_id, user_id, previous_end),
                ) as cursor:
                    if cursor.rowcount != 1:
                        await db.rollback()
                        return None
                async with db.execute(
                    "UPDATE shop_user_balance SET balance=balance-? WHERE user_id=? AND balance>=?",
                    (price, user_id, price),
                ) as cursor:
                    if cursor.rowcount != 1:
                        await db.rollback()
                        return None
                row = await self.shop._fetchone_on_connection(
                    db, "SELECT balance FROM shop_user_balance WHERE user_id=?", (user_id,),
                )
                balance = row[0]
                await self.shop._execute_on_connection(
                    db,
                    """INSERT INTO shop_transactions
                       (user_id, timestamp, operation_type, amount, new_balance, operator_id, note, idempotency_key)
                       VALUES (?, ?, 'shop', ?, ?, ?, ?, ?)""",
                    (user_id, datetime.now().isoformat(), -price, balance, user_id, note, f"gradient:{interaction_id}"),
                )
                await db.commit()
                return balance
            except BaseException:
                await db.rollback()
                raise
