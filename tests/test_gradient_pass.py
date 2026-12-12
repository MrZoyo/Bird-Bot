import asyncio
from contextlib import asynccontextmanager
from itertools import count
from types import SimpleNamespace
from unittest.mock import AsyncMock

from bot.cogs.privateroom import gradient
from bot.utils.shop_db import ShopDatabaseManager


class Member:
    id = 42

    def __init__(self, roles):
        self.roles = roles

    async def remove_roles(self, *roles, **kwargs):
        self.roles = [r for r in self.roles if r not in roles]

    async def add_roles(self, role, **kwargs):
        assert not any(r.id in {1, 2, 3, 6} for r in self.roles)
        self.roles.append(role)


class Shop:
    def __init__(self, path):
        self.shop_db = ShopDatabaseManager(str(path / 'test.db'))
        self.main_config = {'guild_id': 7}
        self.gradient_config = dict(
            enabled=True, role_ids={'glacier': 1, 'sunset': 2, 'nebula': 3},
            sponsor_role_id=4, price=600, sponsor_price=500, duration_days=31,
        )
        self.roles = {i: SimpleNamespace(id=i, is_assignable=lambda: True, permissions=SimpleNamespace(value=0),
                                         secondary_colour=1, tertiary_colour=None)
                      for i in range(1, 7)}
        self.member = Member([self.roles[5]])
        self.guild = SimpleNamespace(
            id=7, fetch_member=AsyncMock(return_value=self.member), get_role=self.roles.get,
            me=SimpleNamespace(guild_permissions=SimpleNamespace(manage_roles=True)),
        )
        self.bot = SimpleNamespace(get_guild=lambda i: self.guild if i == 7 else None)
        self.gradient = gradient.GradientService(self)
        self.ids = count(100)

    def interaction(self):
        return SimpleNamespace(
            user=self.member, guild=self.guild, id=next(self.ids), response=AsyncMock(),
            edit_original_response=AsyncMock(),
        )

    async def click(self, key=None, *, view=None):
        interaction = self.interaction()
        if view:
            assert await view.interaction_check(interaction)
            await view.children[0].callback(interaction)
        else:
            await self.gradient.select(interaction, key)
        interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=view is None)
        return interaction.edit_original_response.await_args.kwargs['view']


@asynccontextmanager
async def fixture(path):
    shop = Shop(path)
    try:
        await shop.gradient.initialize()
        await shop.shop_db.update_user_balance(42, 1500)
        yield shop
    finally:
        await shop.shop_db.close()


def test_gradient_sponsor_purchase_switch_toggle_and_renew(tmp_path):
    async def scenario():
        async with fixture(tmp_path) as s:
            s.member.roles.append(s.roles[4])
            offer = await s.click('glacier')
            assert offer.quote.price == 500
            assert await s.shop_db.get_user_balance(42) == 1500
            stranger = s.interaction()
            stranger.user = SimpleNamespace(id=99)
            assert not await offer.interaction_check(stranger)
            await s.click(view=offer)
            assert s.member.roles == [s.roles[5], s.roles[4], s.roles[1]]
            first = await s.gradient.db.get(42)
            await s.click('sunset')
            assert s.member.roles == [s.roles[5], s.roles[4], s.roles[2]]
            off = await s.click('sunset')
            assert s.member.roles == [s.roles[5], s.roles[4]]
            assert await s.shop_db.get_user_balance(42) == 1000
            renew = await s.click(view=off)
            assert renew.quote.previous_end == first.expires_at
            await s.click(view=renew)
            assert s.member.roles == [s.roles[5], s.roles[4]]
            assert (await s.gradient.db.get(42)).expires_at == first.expires_at + 31 * 86400
            assert await s.shop_db.get_user_balance(42) == 500
            assert await s.shop_db.get_transaction_count(42) == 2

    asyncio.run(scenario())


def test_existing_pass_gets_firefly_for_free_and_tracks_it_until_expiry(tmp_path, monkeypatch):
    async def scenario():
        async with fixture(tmp_path) as s:
            assert await s.click('firefly') is None
            await s.click(view=await s.click('glacier'))
            first = await s.gradient.db.get(42)
            assert first.role_ids == {1, 2, 3}
            s.gradient_config['role_ids']['firefly'] = 6
            await s.click('firefly')
            assert s.member.roles == [s.roles[5], s.roles[6]]
            upgraded = await s.gradient.db.get(42)
            assert upgraded.role_ids == {1, 2, 3, 6}
            assert upgraded.expires_at == first.expires_at
            await s.click('firefly')
            assert s.member.roles == [s.roles[5]]
            status = await s.click('firefly')
            assert await s.shop_db.get_transaction_count(42) == 1
            assert await s.shop_db.get_user_balance(42) == 900
            await s.click(view=await s.click(view=status))
            end = (await s.gradient.db.get(42)).expires_at
            assert end == first.expires_at + 31 * 86400
            assert await s.shop_db.get_user_balance(42) == 300
            assert s.member.roles == [s.roles[5], s.roles[6]]
            del s.gradient_config['role_ids']['firefly']
            monkeypatch.setattr(gradient, 'time', SimpleNamespace(time=lambda: end))
            await gradient.GradientService(s).expire()
            assert s.member.roles == [s.roles[5]]
    asyncio.run(scenario())


def test_firefly_purchase_and_switch_back(tmp_path):
    async def scenario():
        async with fixture(tmp_path) as s:
            s.gradient_config['role_ids']['firefly'] = 6
            offer = await s.click('firefly')
            assert offer.quote.role_id == 6 and offer.quote.price == 600
            await s.click(view=offer)
            assert s.member.roles == [s.roles[5], s.roles[6]]
            await s.click('nebula')
            assert s.member.roles == [s.roles[5], s.roles[3]]
            assert await s.shop_db.get_user_balance(42) == 900
    asyncio.run(scenario())


def test_gradient_double_confirm_stale_price_and_sales_guard(tmp_path):
    async def scenario():
        async with fixture(tmp_path) as s:
            stale = await s.click('nebula')
            s.member.roles.append(s.roles[4])
            assert await s.click(view=stale) is None
            s.member.roles.pop()
            blocked = await s.click('glacier')
            s.gradient_config['enabled'] = False
            assert await s.click(view=blocked) is None
            s.gradient_config['enabled'] = True
            s.roles[2].permissions.value = 8
            assert await s.click('sunset') is None
            s.roles[2].permissions.value = 0
            s.roles[2].tertiary_colour = 1
            assert await s.click('sunset') is None
            s.roles[2].tertiary_colour = None
            s.roles[2].secondary_colour = None
            assert await s.click('sunset') is None
            s.roles[2].secondary_colour = 1
            assert await s.shop_db.get_user_balance(42) == 1500
            a, b = await asyncio.gather(s.click('nebula'), s.click('glacier'))
            results = await asyncio.gather(s.click(view=a), s.click(view=b))
            assert results.count(None) == 1
            assert len(s.member.roles) == 2
            assert await s.shop_db.get_transaction_count(42) == 1
            assert await s.shop_db.get_user_balance(42) == 900

    asyncio.run(scenario())


def test_gradient_grant_error_balance_race_and_failed_ledger(tmp_path):
    async def scenario():
        async with fixture(tmp_path) as s:
            grant = s.member.add_roles
            s.member.add_roles = AsyncMock(side_effect=RuntimeError('cannot add'))
            assert await s.click(view=await s.click('sunset')) is None
            assert await s.shop_db.get_user_balance(42) == 1500

            async def concurrent_spend(*args, **kwargs):
                await grant(*args, **kwargs)
                await s.shop_db.update_user_balance(42, -1000)

            s.member.add_roles = concurrent_spend
            assert await s.click(view=await s.click('glacier')) is None
            assert s.member.roles == [s.roles[5]]
            assert await s.shop_db.get_user_balance(42) == 500
            assert await s.click('nebula') is None

            s.member.add_roles = grant
            await s.shop_db.update_user_balance(42, 1000)
            await s.shop_db._execute_write("""
                CREATE TRIGGER reject_payment BEFORE INSERT ON shop_transactions
                BEGIN SELECT RAISE(FAIL, 'test rollback'); END
            """)
            assert await s.click(view=await s.click('nebula')) is None
            assert s.member.roles == [s.roles[5]]
            assert await s.shop_db.get_user_balance(42) == 1500
            assert await s.shop_db.get_transaction_count(42) == 0
            assert (await s.gradient.db.get(42)).expires_at == 0

    asyncio.run(scenario())


def test_gradient_expiry_retries_after_restart_without_sale_config(tmp_path, monkeypatch):
    async def scenario():
        async with fixture(tmp_path) as s:
            await s.click(view=await s.click('nebula'))
            end = (await s.gradient.db.get(42)).expires_at
            monkeypatch.setattr(gradient, 'time', SimpleNamespace(time=lambda: end))
            s.gradient_config = {'enabled': False}
            restarted = gradient.GradientService(s)
            await restarted.initialize()
            remove = s.member.remove_roles
            s.member.remove_roles = AsyncMock(side_effect=RuntimeError('temporary failure'))
            await restarted.expire()
            assert await restarted.db.due(end) == [42]
            s.member.remove_roles = remove
            await restarted.expire()
            assert s.member.roles == [s.roles[5]]
            assert await restarted.db.due(end) == []
            # Simulate a crash after a successful initial grant, before payment.
            await restarted.db.track(42, frozenset({1, 2, 3}))
            s.member.roles.append(s.roles[1])
            await restarted.expire()
            assert s.member.roles == [s.roles[5]]
            assert await restarted.db.due(end) == []

    asyncio.run(scenario())
