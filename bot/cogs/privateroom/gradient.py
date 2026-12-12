"""Private gradient pass checkout and guild role lifecycle."""

import asyncio
import logging
import time
from dataclasses import dataclass
from weakref import WeakValueDictionary

import discord

from bot.utils import fmt_guild, fmt_role, fmt_user, t
from bot.utils.gradient_db import GradientDatabase


@dataclass(frozen=True)
class Quote:
    price: int
    days: int
    previous_end: int
    role_id: int | None  # None means renewal, which must not change the selected color.


class GradientActions(discord.ui.View):
    """Owner-only prompt. A status message offers renewal, then a second click confirms it."""

    def __init__(self, service, owner: int, key: str | None = None, quote: Quote | None = None):
        super().__init__(timeout=180)
        self.service, self.owner, self.key, self.quote = service, owner, key, quote
        self.used = False
        label = t('privateroom.gradient.renew')
        if quote:
            label = t('privateroom.gradient.confirm_buy') if key else t('privateroom.gradient.confirm_renew')
        submit = discord.ui.Button(label=label, style=discord.ButtonStyle.primary)
        submit.callback = self.submit
        self.add_item(submit)
        if quote:
            cancel = discord.ui.Button(label=t('privateroom.gradient.cancel'), style=discord.ButtonStyle.secondary)
            cancel.callback = self.cancel
            self.add_item(cancel)

    async def interaction_check(self, interaction):
        if interaction.user.id != self.owner or self.used:
            await interaction.response.send_message(t('privateroom.gradient.unavailable'), ephemeral=True)
            return False
        self.used = True
        return True

    async def submit(self, interaction):
        await self.service.respond(interaction, self.key, self.quote, update=True)

    async def cancel(self, interaction):
        await interaction.response.edit_message(content=t('privateroom.gradient.cancelled'), view=None)


class GradientService:
    def __init__(self, cog):
        self.cog = cog
        self.guild_id = int(cog.main_config['guild_id'])
        self.db = GradientDatabase(cog.shop_db, self.guild_id)
        self._locks = WeakValueDictionary()

    def checkout_lock(self, user_id: int) -> asyncio.Lock:
        """Serialize a member's room and color purchases against the same balance."""
        return self._locks.setdefault(user_id, asyncio.Lock())

    async def initialize(self):
        await self.db.initialize()

    async def select(self, interaction: discord.Interaction, key: str):
        await self.respond(interaction, key)

    async def respond(self, interaction, key, quote=None, *, update=False):
        # Public button: create an ephemeral response. Private actions only edit that response.
        await interaction.response.defer(ephemeral=True, thinking=not update)
        try:
            async with self.checkout_lock(interaction.user.id):
                content, view = await self._process(interaction, key, quote)
        except Exception:
            logging.exception("Gradient action failed for %s in %s", fmt_user(interaction.user), fmt_guild(interaction.guild))
            content, view = t('privateroom.gradient.error'), None
        await interaction.edit_original_response(content=content, view=view)

    async def _process(self, interaction, key, confirmed):
        conf = self.cog.gradient_config
        guild = interaction.guild
        if not conf.get('enabled') or not guild or guild.id != self.guild_id:
            return t('privateroom.gradient.unavailable'), None

        ids = conf['role_ids']
        sponsor = conf.get('sponsor_role_id')
        if (set(ids) != {'glacier', 'sunset', 'nebula'} or len(set(ids.values())) != 3
                or sponsor in ids.values() or (key is not None and key not in ids)):
            return t('privateroom.gradient.unavailable'), None
        roles = {color: guild.get_role(rid) for color, rid in ids.items()}
        uid = interaction.user.id
        member = await guild.fetch_member(uid)
        current = await self.db.get(uid)
        active = current.expires_at > time.time()
        # A stale purchase must never turn into a switch, nor an expired renewal into a purchase.
        if (confirmed and confirmed.previous_end != (current.expires_at if active else 0)) or (not active and not key):
            return t('privateroom.gradient.changed'), None

        target = roles.get(key)
        tracked = current.role_ids.union(ids.values())
        # A member can take off their color even if another role lost its gradient.
        if active and target and target in member.roles:
            await self._switch(member, tracked, None)
            return self._status(uid, None, current.expires_at)

        for color, role in roles.items():
            if (not role or not role.is_assignable() or role.permissions.value
                    or role.secondary_colour is None or role.tertiary_colour is not None
                    or not guild.me.guild_permissions.manage_roles):
                logging.warning("Invalid gradient role %s in %s", fmt_role(role or ids[color]), fmt_guild(guild))
                return t('privateroom.gradient.unavailable'), None
        if active and key:
            if tracked != current.role_ids:
                await self.db.track(uid, tracked)
            await self._switch(member, tracked, target)
            return self._status(uid, key, current.expires_at)

        price = conf['sponsor_price'] if sponsor and any(r.id == sponsor for r in member.roles) else conf['price']
        days = conf['duration_days']
        if price <= 0 or days <= 0:
            return t('privateroom.gradient.unavailable'), None
        quote = Quote(price, days, current.expires_at if active else 0, target.id if target else None)
        if confirmed and quote != confirmed:
            return t('privateroom.gradient.changed'), None
        balance = await self.cog.shop_db.get_user_balance(uid)
        if balance < price:
            return t('privateroom.gradient.balance_low', price=price, balance=balance), None
        if not confirmed:
            title = (t('privateroom.gradient.purchase_title', color=t(f'privateroom.gradient.{key}'))
                     if key else t('privateroom.gradient.renew_title'))
            detail = t('privateroom.gradient.quote', days=days, price=price, balance=balance)
            return f"{title}\n{detail}", GradientActions(self, uid, key, quote)

        note = (t('privateroom.gradient.buy_note', days=days) if key
                else t('privateroom.gradient.renew_note', days=days))
        # Never hold a SQLite write transaction across Discord HTTP calls. An interrupted
        # first grant remains due for removal until the ledger and expiry commit together.
        paid = None
        if target:
            await self.db.track(uid, tracked)
        try:
            if target:
                await self._switch(member, tracked, target)
            end = max(int(time.time()), current.expires_at) + days * 86400
            paid = await self.db.pay(uid, previous_end=current.expires_at, new_end=end,
                                     price=price, note=note, interaction_id=interaction.id)
        finally:
            if target and paid is None:
                await self._expire_one(guild, uid)
        if paid is None:
            return t('privateroom.gradient.changed'), None
        message, view = self._status(uid, key, end, renewed=not key)
        return message + '\n' + t('privateroom.gradient.paid', price=price, balance=paid), view

    def _status(self, uid, key, end, *, renewed=False):
        if renewed:
            state = t('privateroom.gradient.renewed')
        elif key:
            state = t('privateroom.gradient.active', color=t(f'privateroom.gradient.{key}'))
        else:
            state = t('privateroom.gradient.inactive')
        return state + '\n' + t('privateroom.gradient.until', end=end), GradientActions(self, uid)

    @staticmethod
    async def _switch(member, tracked, target):
        # Mutate only these roles, preserving concurrent edits to unrelated memberships.
        remove = [r for r in member.roles if r.id in tracked and r != target]
        if remove:
            await member.remove_roles(*remove, reason='Gradient pass')
        if target and target not in member.roles:
            await member.add_roles(target, reason='Gradient pass')

    async def _expire_one(self, guild, uid):
        current = await self.db.get(uid)
        if current.expires_at > time.time() or not current.role_ids:
            return
        try:
            member = await guild.fetch_member(uid)
            await self._switch(member, current.role_ids, None)
        except discord.NotFound as exc:
            if exc.code != 10007:  # Unknown Member, no remaining guild roles.
                raise
        await self.db.clear(uid, current.expires_at)

    async def expire(self):
        """Keep retrying failures, including after sales are disabled or role IDs change."""
        guild = self.cog.bot.get_guild(self.guild_id)
        if not guild:
            return
        for uid in await self.db.due(int(time.time())):
            try:
                async with self.checkout_lock(uid):
                    await self._expire_one(guild, uid)
            except Exception:
                logging.exception("Gradient cleanup failed for %s in %s", fmt_user(uid), fmt_guild(guild))
