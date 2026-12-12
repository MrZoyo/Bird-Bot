import asyncio
from importlib import import_module
from pathlib import Path
from shutil import copyfile
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from discord.ext import commands, tasks

from bot import main
from bot.cogs.voice_channel import VoiceStateCog
from bot.utils import config


@pytest.fixture
def offline(tmp_path, monkeypatch):
    """Use discord.py's own cog registry without logging in or loading local settings."""
    for name in ("KEY", "KEY_FILE", "REQUIRE_ENCRYPTION", "CREATE_KEY_FILE"):
        monkeypatch.delenv(f"DCGSH_DB_{name}", raising=False)
    conf = {
        "guild_id": 1, "admin_channel_id": 42, "locale": "zh_CN",
        "db_path": str(tmp_path / "test.db"),
        "logging_file": str(tmp_path / "bot.log"),
        "keyword_log_file": str(tmp_path / "keywords.log"),
        "room_log_file": str(tmp_path / "rooms.log"),
        "features": {s["feature"]: False for s in main.COG_SPECS if s["feature"] != "dnd"},
    }
    monkeypatch.setattr(config, "_config_dir", lambda: tmp_path)
    monkeypatch.setattr(config, "_configs", {"main": conf})
    monkeypatch.setattr(config, "_locales", {})
    monkeypatch.setattr(import_module("bot.utils.config"), "project_path", tmp_path.joinpath)
    return conf


async def manual_sync(bot, channel_id):
    ctx = Mock(spec=commands.Context, channel=Mock(id=channel_id), send=AsyncMock())
    await bot.get_command("synccommands")(ctx)
    ctx.send.assert_awaited_once()


@pytest.mark.parametrize(("flag", "yaml", "status"), [
    (False, None, "disabled"),
    (True, None, "missing_config"),
    (True, "{}", "missing_config"),
    (True, "welcome_channel_id: 1", "failed"),
    ("false", None, "invalid_config"),
])
def test_publication_requires_a_complete_set_of_enabled_cogs(offline, tmp_path, flag, yaml, status):
    offline["features"]["welcome"] = flag
    if yaml is not None:
        (tmp_path / "welcome.yaml").write_text(yaml, encoding="utf-8")

    async def scenario():
        async with main.create_bot() as bot:
            bot.tree.sync = AsyncMock(return_value=[])
            await main.setup_hook(bot)
            assert bot.cog_load_status["WelcomeCog"] == status
            assert bot.tree.get_command("dnd_roll") is not None  # An omitted feature defaults to enabled.
            expected = 2 if status == "disabled" else 0
            assert bot.tree.sync.await_count == expected

            bot.tree.sync.reset_mock()
            await manual_sync(bot, 99)
            bot.tree.sync.assert_not_awaited()
            await manual_sync(bot, 42)
            assert bot.tree.sync.await_count == expected

    asyncio.run(scenario())


def test_failed_registration_releases_resources_and_allows_reload(offline):
    async def scenario():
        async with main.create_bot() as bot:
            bot.tree.sync = AsyncMock(return_value=[])
            await main.setup_hook(bot)
            bot.tree.sync.reset_mock()

            @discord.app_commands.command(name="vc_list")
            async def existing(interaction: discord.Interaction):
                """Command already registered by another module."""

            bot.tree.add_command(existing)
            voice = VoiceStateCog(bot)
            with pytest.raises(discord.app_commands.CommandAlreadyRegistered):
                await bot.add_cog(voice)
            assert bot.tree.get_command("vc_list") is existing
            assert voice.cleanup_task.get_task().done()
            assert voice.db._persistent_connection is None
            await manual_sync(bot, 42)
            bot.tree.sync.assert_not_awaited()

            bot.tree.remove_command("vc_list")
            await bot.add_cog(voice)
            await manual_sync(bot, 42)
            assert bot.tree.sync.await_count == 2
            first = voice.cleanup_task.get_task()
            assert voice.db._persistent_connection is not None
            await bot.add_cog(VoiceStateCog(bot), override=True)
            assert first.done()
            assert voice.db._persistent_connection is None
            assert bot.get_cog("VoiceStateCog").cleanup_task.is_running()

    asyncio.run(scenario())


def test_template_startup_and_shutdown_release_background_resources(offline, tmp_path):
    offline["features"] = {}
    for template in (Path(main.__file__).parent / "config").glob("*.yaml.example"):
        copyfile(template, tmp_path / template.stem)

    async def scenario():
        async with main.create_bot() as bot:
            bot.tree.sync = AsyncMock(return_value=[])
            await main.setup_hook(bot)
            assert {name: type(cog).__name__ for name, cog in bot.cogs.items()} == {
                spec["cog_name"]: spec["class_name"] for spec in main.COG_SPECS
            }
            assert bot.tree.sync.await_count == 2
            session = bot.get_cog("WelcomeCog").session
            jobs = [
                loop.get_task() for cog in bot.cogs.values() for loop in vars(cog).values()
                if isinstance(loop, tasks.Loop) and loop.is_running()
            ]
            assert jobs and not session.closed
            check = await bot.remove_cog("CheckStatusCog")
            assert check.check_voice_status_task.get_task().done()
            await bot.add_cog(check)
            assert bot.tree.get_command("Where Is", type=discord.AppCommandType.user) is check.where_is_menu

        assert all(job.done() for job in jobs)
        assert session.closed
        assert check.check_voice_status_task.get_task().done()

    asyncio.run(scenario())
