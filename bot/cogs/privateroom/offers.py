"""Private room prices and the purchase / renewal prompts shown before checkout."""

from typing import NamedTuple

import discord

from bot.utils.i18n import t


class RoomPrice(NamedTuple):
    # Keep the six fields in the order used by deployment price checks.
    hours: float
    percentage: float
    discount: float
    cost: int
    booster: bool
    bonus: float


def booster_hours(conf: dict) -> float:
    return float(conf.get('booster_discount_hours', 30))


def room_price(conf: dict, hours: float, booster: bool) -> RoomPrice:
    bonus = booster_hours(conf) if booster else 0
    # Voice time is recorded in whole seconds. Floor the final points charge once.
    threshold = round(conf['voice_hours_threshold'] * 3600)
    credited = min(threshold, round(hours * 3600) + round(bonus * 3600))
    discount = credited * 100 / threshold
    cost = conf['points_cost'] * (threshold - credited) // threshold
    return RoomPrice(hours, discount, discount, cost, booster, bonus)


def insufficient_funds(price: RoomPrice, balance: int, conf: dict, *, renewal: bool) -> discord.Embed:
    original = conf['points_cost']
    points = t('privateroom.messages.points_label')
    description = (t('privateroom.messages.error_renewal_insufficient_balance_description') if renewal
                   else t('privateroom.messages.error_insufficient_balance_description'))
    embed = discord.Embed(
        title=t('privateroom.messages.error_insufficient_balance_title'),
        description=description, color=discord.Color.red(),
    )
    embed.add_field(
        name=t('privateroom.messages.error_insufficient_balance_original_price'),
        value=f"**{original}** {points}", inline=False,
    )
    embed.add_field(
        name=t('privateroom.messages.error_insufficient_balance_voice_time'),
        value=t('privateroom.messages.error_insufficient_balance_voice_format').format(
            hours=round(price.hours, 1), minutes=int(price.hours * 60), discount=original - price.cost,
        ),
        inline=False,
    )
    if price.bonus > 0:
        embed.add_field(
            name=t('privateroom.messages.booster_bonus_title'),
            value=t('privateroom.messages.booster_bonus_hours').format(bonus_hours=round(price.bonus, 1)),
            inline=False,
        )
    embed.add_field(
        name=t('privateroom.messages.error_insufficient_balance_after_discount'),
        value=f"**{price.cost}** {points}", inline=False,
    )
    embed.add_field(
        name=t('privateroom.messages.error_insufficient_balance_current'),
        value=t('privateroom.messages.error_insufficient_balance_current_format').format(
            balance=balance, needed=price.cost - balance,
        ),
        inline=False,
    )
    footer = t('privateroom.messages.error_insufficient_balance_footer')
    bonus = booster_hours(conf)
    if not price.booster and bonus > 0:
        footer += "\n" + t('privateroom.messages.error_insufficient_balance_booster_info').format(
            booster_hours=round(bonus, 1),
        )
    return embed.set_footer(text=footer)


def confirmation(
    price: RoomPrice, balance: int, *, room_name: str | None = None, remaining: int = 0, extend_days: int = 31,
) -> discord.Embed:
    renewal = room_name is not None
    title = t('privateroom.messages.renewal_confirm_title') if renewal else t('privateroom.messages.confirm_title')
    embed = discord.Embed(title=title, color=discord.Color.gold())
    fields = []
    if renewal:
        fields.append(t('privateroom.messages.renewal_current_room').format(
            room_name=room_name, days_remaining=remaining,
        ))
        fields.append(t('privateroom.messages.renewal_extend_days').format(extend_days=extend_days))
    fields.append(t('privateroom.messages.confirm_last_month').format(hours=round(price.hours, 1)))
    if price.bonus > 0:
        fields.append(t('privateroom.messages.confirm_booster_bonus').format(bonus_hours=round(price.bonus, 1)))
    fields.append(t('privateroom.messages.confirm_discount').format(discount=round(price.discount, 1)))
    cost_text = t('privateroom.messages.renewal_cost') if renewal else t('privateroom.messages.confirm_cost')
    fields.append(cost_text.format(cost=price.cost))
    fields.append(t('privateroom.messages.confirm_balance').format(balance=balance))
    for value in fields:
        embed.add_field(name="", value=value, inline=False)
    return embed


def restore_confirmation(room: dict) -> discord.Embed:
    return discord.Embed(
        title=t('privateroom.messages.room_restore_title'),
        description=t('privateroom.messages.room_restore_description').format(
            start_date=room['start_date'].strftime("%Y-%m-%d"), end_date=room['end_date'].strftime("%Y-%m-%d"),
        ),
        color=discord.Color.gold(),
    )
