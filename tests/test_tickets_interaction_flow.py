import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import discord
import pytest

from bot.cogs.tickets.cog import TicketsCog
from bot.cogs.tickets.modals import AddUserModal, CloseTicketModal, TicketTypeModal
from bot.cogs.tickets.views import AdminTypeSelectView, DeleteConfirmView, TicketCreateView, TicketThreadView
from bot.utils import config
from bot.utils.i18n import t


@pytest.fixture
def tickets(tmp_path, monkeypatch):
    """Run the actual handlers, permission rules and SQLite writes. Fake only Discord."""
    monkeypatch.setattr(config, "_configs", {
        "main": {"guild_id": 1, "locale": "zh_CN", "db_path": str(tmp_path / "tickets.db")},
        "tickets": {"admin_users": [], "admin_roles": []},
    })
    monkeypatch.setattr(config, "_locales", {})

    async def build(existing=True):
        events = []

        def record(name, result=None):
            async def perform(*args, **kwargs):
                events.append(name)
                return result
            return AsyncMock(side_effect=perform)

        def member(uid):
            return Mock(
                id=uid, display_name=f"user-{uid}", mention=f"<@{uid}>", bot=False,
                send=record(f"dm-{uid}"), get_role=lambda _: None,
                guild_permissions=SimpleNamespace(manage_channels=False),
            )

        users = {uid: member(uid) for uid in (123, 456, 701, 702)}
        guild = SimpleNamespace(id=1, get_member=users.get, get_role=lambda _: None, get_thread=lambda _: None)
        for user in users.values():
            user.guild = guild
        control = SimpleNamespace(id=888, edit=record("disable"))
        thread = Mock(
            spec=discord.Thread, id=700, guild=guild, archived=False, mention="<#700>",
            add_user=record("add"), send=record("controls", control), delete=record("delete"),
            fetch_message=AsyncMock(return_value=control), edit=record("archive"),
        )
        parent = SimpleNamespace(id=10, create_thread=record("create", thread))
        info = SimpleNamespace(id=20, send=record("log"))
        guild.get_channel = {10: parent, 20: info}.get
        bot = SimpleNamespace(
            user=SimpleNamespace(id=999), is_ready=lambda: False, get_channel={20: info, 700: thread}.get,
        )
        cog = TicketsCog(bot)
        await cog.cog_load()
        db = cog.db_manager
        assert await db.set_config(10, 20, 30)
        cog.ticket_types["support"] = {
            "description": "Support", "guide": "Describe the issue", "admin_users": [456],
        }
        if existing:
            assert await db.create_ticket(thread.id, control.id, 123, "support", parent.id, 7)

        def interaction(uid=123):
            return SimpleNamespace(
                user=users[uid], guild=guild, channel=thread,
                response=SimpleNamespace(
                    send_message=record("response"), edit_message=record("edit"),
                    defer=record("defer"), is_done=Mock(return_value=False),
                ),
                followup=SimpleNamespace(send=record("followup")),
            )

        return SimpleNamespace(
            cog=cog, db=db, events=events, users=users, interaction=interaction,
            parent=parent, info=info, thread=thread, control=control,
        )

    return build


def test_ticket_create_panel_pairs_each_type_with_right_side_button(tickets):
    ticket_types = {f"type-{i}": {"description": f"Description {i}"} for i in range(6)}
    view = TicketCreateView(cog=object(), ticket_types=ticket_types)
    container = view.to_components()[0]

    assert view.has_components_v2() is True
    assert container["type"] == 17
    assert container["components"][0]["content"].startswith("### " + t("tickets.messages.ticket_main_title"))
    type_rows = container["components"][1:-2]
    assert [component["type"] for component in type_rows] == [14, 9] * len(ticket_types)
    assert container["components"][-2]["type"] == 14
    assert container["components"][-1]["content"] == "-# " + t("tickets.messages.ticket_main_footer")

    for index, section in enumerate(type_rows[1::2]):
        assert section["components"][0]["content"] == f"**type-{index}**\nDescription {index}"
        assert section["accessory"]["label"] == t("tickets.messages.ticket_create_button_label")
        assert section["accessory"]["custom_id"] == f"create_ticket_type-{index}"


async def confirm_ticket(h, *, revoke=None):
    interaction = h.interaction()
    panel = TicketCreateView(h.cog, h.cog.ticket_types)
    interaction.response.send_modal = AsyncMock()
    await panel.create_ticket_callback(interaction, "support")
    modal = interaction.response.send_modal.await_args.args[0]
    if revoke:
        data = h.cog.ticket_types["support"].copy()
        data["admin_users"] = [uid for uid in data["admin_users"] if uid != revoke]
        assert await h.db.upsert_ticket_type("support", data)
        await h.cog._refresh_ticket_types()
        assert revoke not in h.cog.ticket_types["support"]["admin_users"]
    modal.confirm_input._value = "yes"
    await modal.on_submit(interaction)
    return interaction


def test_confirmation_creates_ticket_before_logging_and_notifying(tickets):
    async def scenario():
        h = await tickets(existing=False)
        h.cog.conf["admin_users"] = [456]  # The same admin is also configured for this type.
        h.cog.ticket_types["support"]["admin_users"].append(701)
        interaction = await confirm_ticket(h, revoke=701)
        assert h.thread.add_user.await_args_list == [call(h.users[123]), call(h.users[456])]
        h.users[701].send.assert_not_awaited()
        assert h.events[0:2] == ["defer", "create"]
        assert h.parent.create_thread.await_args.kwargs["type"] == discord.ChannelType.private_thread
        assert h.thread.send.await_args.kwargs["view"].thread_id == 700
        assert (await h.db.fetch_ticket(700))["message_id"] == h.control.id
        assert await h.db.check_member_exists(700, 456)
        interaction.followup.send.assert_awaited_once_with(
            t("tickets.messages.ticket_create_success", thread="<#700>"), ephemeral=True,
        )
        assert h.events.index("controls") < h.events.index("followup") < h.events.index("log")
        assert h.events.index("followup") < h.events.index("dm-456")
        h.users[456].send.assert_awaited_once()
        assert h.users[123].send.await_args.kwargs["embed"].title == t("tickets.messages.ticket_created_dm_title")
        assert h.info.send.await_args.kwargs["view"].children[0].url == "https://discord.com/channels/1/700"

    asyncio.run(scenario())


def test_failed_registration_cleans_up_new_thread(tickets):
    async def scenario():
        h = await tickets(existing=False)
        h.db.create_ticket = AsyncMock(return_value=False)
        interaction = await confirm_ticket(h)
        assert h.events[-2:] == ["delete", "followup"]
        interaction.followup.send.assert_awaited_once_with(t("tickets.messages.ticket_create_db_error"), ephemeral=True)
        assert await h.db.get_active_tickets() == []

    asyncio.run(scenario())


def test_ticket_admin_actions_require_the_matching_type(tickets):
    async def scenario():
        h = await tickets()
        h.cog.ticket_types["other"] = {"admin_users": [123]}
        panel = TicketThreadView(h.cog, thread_id=700, type_name="support")
        for action in (
            panel.accept_callback,
            lambda interaction: TicketsCog.accept_ticket_command.callback(h.cog, interaction),
            lambda interaction: TicketsCog.close_ticket_command.callback(h.cog, interaction, "done"),
        ):
            interaction = h.interaction()
            await action(interaction)
            interaction.response.send_message.assert_awaited_once_with(
                t("tickets.messages.ticket_admin_only"), ephemeral=True,
            )
        ticket = await h.db.fetch_ticket(700)
        assert (ticket["is_accepted"], ticket["is_closed"]) == (0, 0)

    asyncio.run(scenario())


def test_type_management_rechecks_authority_and_original_category(tickets):
    async def scenario():
        h = await tickets()
        h.cog.conf["admin_users"] = [456]
        category = h.cog.ticket_types["support"]
        assert await h.db.upsert_ticket_type("support", category)
        for origin in (None, SimpleNamespace(id=2)):
            request = h.interaction(456)
            request.guild = origin
            request.user = SimpleNamespace(id=456, guild=origin, guild_permissions=SimpleNamespace(manage_channels=True))
            await TicketsCog.edit_ticket_type.callback(h.cog, request)
            request.response.send_message.assert_awaited_once_with(t("tickets.messages.admin_no_permission"), ephemeral=True)

        edit = TicketTypeModal(h.cog, "support")
        edit.type_name._value = "support"
        edit.guide._value = "changed"
        delete = DeleteConfirmView(h.cog, "support")
        grant = AdminTypeSelectView(h.cog, "add", "user", 701)
        h.cog.bot.fetch_user = AsyncMock(return_value=h.users[701])
        h.cog.conf["admin_users"].clear()
        await delete.confirm_delete.callback(h.interaction(456))
        await edit.on_submit(h.interaction(456))
        assert (await h.db.list_ticket_types())["support"] == category

        h.cog.conf["admin_users"].append(456)
        await DeleteConfirmView(h.cog, "support").confirm_delete.callback(h.interaction(456))
        await edit.on_submit(h.interaction(456))
        assert not await h.db.list_ticket_types()
        assert await h.db.upsert_ticket_type("support", category)
        await h.cog._refresh_ticket_types()
        await edit.on_submit(h.interaction(456))
        assert (await h.db.list_ticket_types())["support"] == category
        request = h.interaction(456)
        request.data = {"values": [grant.children[0].options[1].value]}
        await grant.select_callback(request)
        request.followup.send.assert_awaited_once_with(t("tickets.messages.ticket_type_missing"), ephemeral=True)
        current = TicketTypeModal(h.cog, "support")
        current.type_name._value = "support"
        current.guide._value = "new guide"
        await current.on_submit(h.interaction(456))
        saved = (await h.db.list_ticket_types())["support"]
        assert saved["guide"] == "new guide" and saved["admin_users"] == [456]

    asyncio.run(scenario())


def test_accept_button_updates_controls_before_followup_and_creator_dm(tickets):
    async def scenario():
        h = await tickets()
        interaction = h.interaction(456)
        panel = TicketThreadView(h.cog, thread_id=700, type_name="support")
        await panel.accept_callback(interaction)
        assert h.events == ["edit", "followup", "log", "dm-123"]
        assert interaction.response.edit_message.await_args.kwargs["view"].children[0].disabled is True
        assert interaction.followup.send.await_args.kwargs["embed"].title == t("tickets.messages.ticket_accepted_title")
        assert h.users[123].send.await_args.kwargs["embed"].title == t("tickets.messages.ticket_accepted_dm_title")
        assert (await h.db.get_ticket_history(700))["accepted_by"] == 456

    asyncio.run(scenario())


def test_collaborators_can_be_added_by_command_and_modal(tickets):
    async def scenario():
        h = await tickets()
        await TicketsCog.add_user_command.callback(h.cog, h.interaction(), h.users[701])
        modal = AddUserModal(h.cog, thread_id=700)
        modal.user_input._value = "702"
        await modal.on_submit(h.interaction())

        assert h.thread.add_user.await_args_list == [call(h.users[701]), call(h.users[702])]
        assert h.events == ["add", "response", "log", "add", "response", "log", "dm-702"]
        assert h.users[702].send.await_args.kwargs["view"].children[0].url == "https://discord.com/channels/1/700"
        history = await h.db.get_ticket_history(700)
        assert {m["user_id"] for m in history["members"]} == {123, 701, 702}

    asyncio.run(scenario())


def test_admin_command_and_participant_modal_close_and_archive_their_tickets(tickets):
    async def scenario():
        h = await tickets()
        # The thread is present only on the interaction after a cold start.
        modal = CloseTicketModal(h.cog, thread_id=700)
        modal.reason_input._value = "resolved"
        interaction = h.interaction()
        error = discord.HTTPException(SimpleNamespace(status=503, reason="busy"), "busy")
        interaction.response.send_message.side_effect = error
        archive = h.thread.edit.side_effect
        h.thread.edit.side_effect = [error, None]
        await modal.on_submit(interaction)
        assert h.events == ["disable", "log", "dm-123"]
        await TicketsCog.close_ticket_command.callback(h.cog, h.interaction(456), "retry")
        row = await h.db.get_ticket_history(700)
        assert (row["closed_by"], row["close_reason"]) == (123, "resolved")
        assert h.events == ["disable", "log", "dm-123", "response", "disable"]
        assert all(button.disabled for button in h.control.edit.await_args.kwargs["view"].children)
        assert h.thread.edit.await_args_list == [call(locked=True, archived=True)] * 2
        h.thread.edit.side_effect = archive
        assert h.users[123].send.await_args.kwargs["embed"].title == t("tickets.messages.close_dm_title")

        h.events.clear()
        h.thread.id = 800
        assert await h.db.create_ticket(800, 888, 123, "support", 10, 8)
        await TicketsCog.accept_ticket_command.callback(h.cog, h.interaction(456))
        await TicketsCog.close_ticket_command.callback(h.cog, h.interaction(456), "done")
        assert h.events == ["response", "log", "dm-123", "response", "disable", "log", "archive", "dm-123"]
        row = await h.db.get_ticket_history(800)
        assert (row["accepted_by"], row["closed_by"], row["close_reason"]) == (456, 456, "done")
        assert "done" in h.info.send.await_args.kwargs["embed"].description

    asyncio.run(scenario())
