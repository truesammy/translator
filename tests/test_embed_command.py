from types import SimpleNamespace

import discord
import pytest
from cryptography.fernet import Fernet

from test_discord_io import FakeWebhook, fake_message
from translator_bot.bot import TranslatorBot
from translator_bot.commands.embed import (
    EmbedInputError,
    EmbedModal,
    with_editor,
    without_editor,
    build_embed,
    format_color,
    parse_color,
    parse_image_url,
    parse_message_ref,
    register_embed_commands,
)
from translator_bot.config import Config
from translator_bot.db import Store
from translator_bot.discord_io import DiscordPoster
from translator_bot.models import EmbedData, Link


async def test_embed_create_replaces_a_webhook_someone_deleted(tmp_path, monkeypatch):
    bot = TranslatorBot(Config("token", Fernet.generate_key(), tmp_path / "bot.db"))
    bot.store = await Store.open(":memory:")
    await bot.store.add_link(Link(1, 100, 201, "de", None))
    await bot.store.set_webhook(1, 100, 1, "token1")  # deleted in Discord since
    monkeypatch.setattr(
        discord.Webhook, "partial", lambda webhook_id, *args, **kwargs: FakeWebhook(webhook_id, gone=webhook_id == 1)
    )

    async def create_webhook(name):
        return FakeWebhook(2)

    async def fetch_message(message_id):
        return fake_message(id=message_id, from_bot=True, content="", embeds=[discord.Embed(description="Body")])

    everything = discord.Permissions.all()
    channel = SimpleNamespace(
        id=100, mention="<#100>", guild=SimpleNamespace(id=1), permissions_for=lambda me: everything,
        create_webhook=create_webhook, fetch_message=fetch_message,
    )
    relayed, modals, replies = [], [], []

    async def handle_create(msg):
        relayed.append(msg)

    async def send_modal(modal):
        modals.append(modal)

    async def followup(text, **options):
        replies.append(text)

    bot.poster = DiscordPoster(bot, bot.store)
    bot.relay = SimpleNamespace(handle_create=handle_create)
    register_embed_commands(bot)
    create = bot.tree.get_command("embed").get_command("create").callback
    interaction = SimpleNamespace(guild=SimpleNamespace(me=None), response=SimpleNamespace(send_modal=send_modal))
    await create(interaction, channel)
    user = SimpleNamespace(id=42, display_name="Mika", display_avatar=SimpleNamespace(url="https://a"))
    submitted = SimpleNamespace(user=user, guild_id=1, followup=SimpleNamespace(send=followup))
    await modals[0]._on_valid(submitted, EmbedData(description="Body"))
    assert await bot.store.get_webhook(100) == (2, "token2")
    assert await bot.store.get_own_embed(55) == (100, 42)
    assert [msg.id for msg in relayed] == [55] and replies == ["Embed posted in <#100>."]
    await bot.close()


@pytest.mark.parametrize(
    "text,expected", [("", None), ("#ff8800", 0xFF8800), ("FF8800", 0xFF8800), (" #5865f2 ", 0x5865F2)]
)
def test_parse_color(text, expected):
    assert parse_color(text) == expected


@pytest.mark.parametrize("text", ["red", "#12", "#gggggg", "1234567"])
def test_parse_color_rejects(text):
    with pytest.raises(EmbedInputError, match="hex"):
        parse_color(text)


def test_format_color_round_trips():
    assert format_color(0x00FF8) == "#000FF8" and format_color(None) == ""
    assert parse_color(format_color(0x5865F2)) == 0x5865F2


def test_parse_image_url():
    assert parse_image_url("") is None
    assert parse_image_url(" https://x/y.png ") == "https://x/y.png"
    with pytest.raises(EmbedInputError):
        parse_image_url("x/y.png")


@pytest.mark.parametrize("text", ["1234567890", "https://discord.com/channels/1/2/1234567890", " 1234567890 "])
def test_parse_message_ref(text):
    assert parse_message_ref(text) == 1234567890


def test_parse_message_ref_rejects():
    with pytest.raises(EmbedInputError):
        parse_message_ref("not a message")


def test_build_embed():
    embed = build_embed("T", "Body", "#ff0000", "https://i/x.png", "F")
    assert (embed.title, embed.description, embed.color, embed.image_url, embed.footer_text) == (
        "T",
        "Body",
        0xFF0000,
        "https://i/x.png",
        "F",
    )


def test_build_embed_blank_optionals_become_none():
    embed = build_embed("", "Body", "", "", " ")
    assert (embed.title, embed.color, embed.image_url, embed.footer_text) == (None, None, None, None)


def test_build_embed_needs_text():
    with pytest.raises(EmbedInputError):
        build_embed("T", "   ", "", "", "")


async def test_embed_modal_reports_discord_errors_instead_of_hanging():
    replies = []

    async def refuse(interaction, data):
        response = SimpleNamespace(status=403, reason="Forbidden")
        raise discord.Forbidden(response, {"code": 50013, "message": "Missing Permissions"})

    async def defer(**kwargs):
        pass

    async def send(text, **kwargs):
        replies.append(text)

    modal = EmbedModal("New embed", refuse)
    modal.text_input._value = "Body"
    interaction = SimpleNamespace(response=SimpleNamespace(defer=defer), followup=SimpleNamespace(send=send))
    await modal.on_submit(interaction)
    assert len(replies) == 1 and "Missing Permissions" in replies[0]


def test_editor_line_is_added_and_removed_again():
    assert with_editor("Hello", 42) == "Hello\n\nEdited by <@42>"
    assert without_editor("Hello\n\nEdited by <@42>") == "Hello"
    assert without_editor("Hello") == "Hello" and without_editor(None) is None
