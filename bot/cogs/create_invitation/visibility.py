"""Invitation source checks, repeated at display time for existing invitations."""

import discord


def _in_guild(channel, guild_id):
    # A partial channel cannot tell us whether this is a private thread.
    if isinstance(channel, discord.PartialMessageable):
        return False
    guild = getattr(channel, "guild", None)
    return guild is not None and guild.id == guild_id and not guild.unavailable


def allowed_source(channel, guild_id, ignored):
    if not _in_guild(channel, guild_id) or channel.id in ignored:
        return False
    if isinstance(channel, discord.Thread):
        return not channel.is_private() and channel.parent_id not in ignored and channel.parent is not None
    return True


def publicly_visible(channel, guild_id):
    """Room owners may block individual members without closing public recruitment."""
    if not _in_guild(channel, guild_id):
        return False
    everyone = channel.guild.default_role
    return bool(everyone and channel.permissions_for(everyone).view_channel)


def public_board_source(channel, guild_id):
    """Keep content from restricted source channels off the shared board."""
    if isinstance(channel, discord.Thread):
        if channel.is_private():
            return False
        channel = channel.parent
    return publicly_visible(channel, guild_id) and not any(
        overwrite.view_channel is False for overwrite in channel.overwrites.values()
    )
