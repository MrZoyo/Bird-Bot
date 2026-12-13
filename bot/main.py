import asyncio
import logging
from importlib import import_module
from logging.handlers import TimedRotatingFileHandler

import discord
from discord.ext import commands

from bot.utils import check_channel_validity, config, fmt_guild, fmt_user, t
from bot.utils.db_lifecycle import close_cog_databases
from bot.utils.paths import ensure_parent_dir
from bot.utils.slash_translator import SlashTranslator


COG_SPECS = [
    {
        "feature": "voicechannel",
        "cog_name": "VoiceStateCog",
        "module_path": "bot.cogs.voice_channel",
        "class_name": "VoiceStateCog",
        "required_configs": ["voicechannel"],
    },
    {
        "feature": "welcome",
        "cog_name": "WelcomeCog",
        "module_path": "bot.cogs.welcome",
        "class_name": "WelcomeCog",
        "required_configs": ["welcome"],
    },
    {
        "feature": "invitation",
        "cog_name": "CreateInvitationCog",
        "module_path": "bot.cogs.create_invitation",
        "class_name": "CreateInvitationCog",
        "required_configs": ["invitation"],
    },
    {
        "feature": "invite_guard",
        "cog_name": "InviteGuardCog",
        "module_path": "bot.cogs.invite_guard",
        "class_name": "InviteGuardCog",
        "required_configs": ["invite_guard"],
    },
    {
        "feature": "dnd",
        "cog_name": "DnDCog",
        "module_path": "bot.cogs.games.dnd",
        "class_name": "DnDCog",
        "required_configs": [],
    },
    {
        "feature": "checkstatus",
        "cog_name": "CheckStatusCog",
        "module_path": "bot.cogs.check_status",
        "class_name": "CheckStatusCog",
        "required_configs": [],
    },
    {
        "feature": "achievements",
        "cog_name": "AchievementCog",
        "module_path": "bot.cogs.achievement",
        "class_name": "AchievementCog",
        "required_configs": ["achievements"],
    },
    {
        "feature": "spymode",
        "cog_name": "SpyModeCog",
        "module_path": "bot.cogs.games.spymode",
        "class_name": "SpyModeCog",
        "required_configs": [],
    },
    {
        "feature": "giveaway",
        "cog_name": "GiveawayCog",
        "module_path": "bot.cogs.giveaway",
        "class_name": "GiveawayCog",
        "required_configs": ["giveaway"],
    },
    {
        "feature": "role",
        "cog_name": "RoleCog",
        "module_path": "bot.cogs.role",
        "class_name": "RoleCog",
        "required_configs": ["role", "achievements"],
    },
    {
        "feature": "backup",
        "cog_name": "BackupCog",
        "module_path": "bot.cogs.backup",
        "class_name": "BackupCog",
        "required_configs": [],
    },
    {
        "feature": "tickets",
        "cog_name": "TicketsCog",
        "module_path": "bot.cogs.tickets",
        "class_name": "TicketsCog",
        "required_configs": ["tickets"],
    },
    {
        "feature": "shop",
        "cog_name": "ShopCog",
        "module_path": "bot.cogs.shop",
        "class_name": "ShopCog",
        "required_configs": ["shop"],
    },
    {
        "feature": "privateroom",
        "cog_name": "PrivateRoomCog",
        "module_path": "bot.cogs.privateroom",
        "class_name": "PrivateRoomCog",
        "required_configs": ["privateroom", "role"],
    },
    {
        "feature": "ban",
        "cog_name": "BanCog",
        "module_path": "bot.cogs.ban",
        "class_name": "BanCog",
        "required_configs": ["ban"],
    },
    {
        "feature": "teamup_display",
        "cog_name": "TeamupDisplayCog",
        "module_path": "bot.cogs.teamup_display",
        "class_name": "TeamupDisplayCog",
        "required_configs": ["teamup_display"],
    },
]


class DCGameServerHelperBot(commands.Bot):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.cog_load_status: dict[str, str] = {}
        self.log_handlers = []

    async def add_cog(self, cog, /, **kwargs):
        name = cog.qualified_name
        if self.get_cog(name) is not None and not kwargs.get("override"):
            # Let discord.py reject duplicates without unloading the running cog.
            return await super().add_cog(cog, **kwargs)
        try:
            await super().add_cog(cog, **kwargs)
        except (Exception, asyncio.CancelledError):
            self.cog_load_status[name] = "failed"
            # A failed cog_load isn't registered for remove_cog. A later
            # slash-command collision may also leave earlier commands and
            # listeners behind. Only undo registrations owned by this cog.
            for event, callback in cog.get_listeners():
                self.remove_listener(callback, event)
            for command in cog.get_app_commands():
                if self.tree.get_command(command.name) is command:
                    self.tree.remove_command(command.name)
            try:
                await discord.utils.maybe_coroutine(cog.cog_unload)
            except Exception:
                logging.exception("Failed to unload partially loaded cog %s", name)
            finally:
                await close_cog_databases(cog, self.cogs.values())
            raise
        self.cog_load_status[name] = "loaded"

    async def remove_cog(self, name, /, **kwargs):
        # Bot.close() and override=True both go through remove_cog.
        cog = self.get_cog(name)
        if cog is None:
            return None
        self.cog_load_status[name] = "unloaded"
        try:
            return await super().remove_cog(name, **kwargs)
        finally:
            await close_cog_databases(cog, self.cogs.values())

    async def close(self) -> None:
        try:
            await super().close()
        finally:
            for logger, handler in self.log_handlers:
                logger.removeHandler(handler)
                handler.close()
            self.log_handlers.clear()


def _get_missing_configs(config_names):
    missing_configs = []
    for config_name in config_names:
        if not config.config_exists(config_name):
            missing_configs.append(config_name)
            continue

        data = config.reload_config(config_name, silent=True)
        if not isinstance(data, dict) or not data:
            missing_configs.append(config_name)

    return missing_configs


def _load_cog_class(module_path, class_name):
    module = import_module(module_path)
    return getattr(module, class_name)


def build_intents() -> discord.Intents:
    intents = discord.Intents.default()
    intents.members = True
    intents.message_content = True
    intents.voice_states = True
    intents.guild_messages = True
    intents.guild_reactions = True
    intents.presences = False
    return intents


def create_bot():
    intents = build_intents()
    bot = DCGameServerHelperBot(command_prefix="!", intents=intents)

    @bot.event
    async def on_ready():
        guild_id = config.get_config()['guild_id']

        logging.info("Logged in as %s", fmt_user(bot.user))

        for guild in bot.guilds:
            if guild.id == guild_id:
                logging.info("\n机器人已连接到服务器 %s\n", fmt_guild(guild))
                await bot.change_presence(activity=discord.Game(name=f"在 {guild.name} 上搬砖"))
            else:
                logging.info("Bot not allowed to connect to %s", fmt_guild(guild))

    @bot.command()
    async def synccommands(ctx):
        if await check_channel_validity(ctx):
            await sync_commands_once(bot, ctx)

    return bot


def _configure_logging(bot, conf):
    if getattr(bot, "log_handlers", None):
        return
    bot.log_handlers = []
    formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    for name, path in (
        (None, conf["logging_file"]),
        ("keyword_detection", conf.get("keyword_log_file") or "./data/keyword_detection.log"),
        ("room_activity", conf.get("room_log_file") or "./data/room_activity.log"),
    ):
        logger = logging.getLogger(name)
        logger.setLevel(logging.INFO)
        if name:
            logger.propagate = False
        handler = TimedRotatingFileHandler(
            str(ensure_parent_dir(path)), when="midnight",
            backupCount=int(conf.get("log_backup_count", 14)), encoding="utf-8",
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        bot.log_handlers.append((logger, handler))


async def setup_bot(bot):
    conf = config.get_config()
    _configure_logging(bot, conf)
    status = bot.cog_load_status = {}
    flags = config.get_feature_flags()

    for spec in COG_SPECS:
        feature = spec["feature"]
        name = spec["cog_name"]
        if not config.is_feature_enabled(feature):
            if flags.get(feature) is False:
                status[name] = "disabled"
                logging.info("Skipped %s: feature %s is disabled", name, feature)
            else:
                status[name] = "invalid_config"
                logging.error("Skipped %s: invalid feature flag %s", name, feature)
            continue

        try:
            missing = _get_missing_configs(spec["required_configs"])
            if missing:
                status[name] = "missing_config"
                logging.error("Skipped %s: missing, empty or invalid configs: %s", name, ", ".join(missing))
                continue

            cog_class = _load_cog_class(spec["module_path"], spec["class_name"])
            await bot.add_cog(cog_class(bot))
            status[name] = "loaded"
        except Exception:
            status[name] = "failed"
            logging.exception("Failed to load cog %s", name)

    loaded = [name for name, state in status.items() if state == "loaded"]
    if "AchievementCog" not in loaded:
        if "GiveawayCog" in loaded:
            logging.warning("AchievementCog unavailable. Giveaways with entry requirements need achievement data.")
        if "PrivateRoomCog" in loaded:
            logging.warning("AchievementCog unavailable. Room quotes require existing monthly achievement data.")
    logging.info("Loaded %s cogs: %s", len(loaded), ", ".join(loaded))


async def sync_commands_once(bot, ctx=None):
    """Only publish a complete command tree, for both startup and manual sync."""
    status = bot.cog_load_status
    blocked = [
        spec["cog_name"] for spec in COG_SPECS
        if status.get(spec["cog_name"]) not in ("loaded", "disabled")
    ]
    conf = config.get_config()
    if blocked or not isinstance(conf.get("features", {}), dict) or not conf.get("guild_id"):
        logging.warning("Command sync skipped: check main configuration and cogs %s", blocked)
        if ctx is not None:
            await ctx.send(t("main.sync_incomplete"))
        return

    source = "Startup" if ctx is None else "Manual"
    try:
        guild = discord.Object(id=conf["guild_id"])
        global_synced = await bot.tree.sync()
        # Clear guild copies only after the global commands were published.
        bot.tree.clear_commands(guild=guild)
        await bot.tree.sync(guild=guild)
    except Exception:
        logging.exception("%s command sync failed", source)
        if ctx is not None:
            await ctx.send(t("main.sync_failed"))
        return

    logging.info("%s sync: %s global commands synced.", source, len(global_synced))
    if ctx is not None:
        await ctx.send(t("main.sync_complete", count=len(global_synced)))


async def setup_hook(bot):
    # Translator must be set before sync so Discord registers the localized
    # descriptions for every slash command defined on any loaded cog.
    await bot.tree.set_translator(SlashTranslator())
    await setup_bot(bot)
    await sync_commands_once(bot)


def run_bot():
    bot = create_bot()
    bot.setup_hook = lambda: setup_hook(bot)
    bot.run(config.get_config()['token'])
