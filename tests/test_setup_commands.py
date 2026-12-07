from types import SimpleNamespace

import discord
from cryptography.fernet import Fernet

from translator_bot.bot import TranslatorBot
from translator_bot.commands.setup import (
    format_links,
    language_choices,
    missing_target_permissions,
    register_setup_commands,
)
from translator_bot.config import Config
from translator_bot.db import Store
from translator_bot.models import Link


async def test_link_add_starts_catch_up_at_the_command_unless_the_source_has_links(tmp_path):
    bot = TranslatorBot(Config("token", Fernet.generate_key(), tmp_path / "bot.db"))
    bot.store = await Store.open(":memory:")

    async def ensure_webhook(channel):
        pass

    async def ignore(*args, **kwargs):
        pass

    bot.poster = SimpleNamespace(ensure_webhook=ensure_webhook, close=ignore)
    register_setup_commands(bot)
    link_add = bot.tree.get_command("link").get_command("add").callback

    def channel(channel_id):
        everything = discord.Permissions.all()
        return SimpleNamespace(id=channel_id, mention=f"<#{channel_id}>", permissions_for=lambda me: everything)

    def interaction(interaction_id):
        return SimpleNamespace(
            id=interaction_id,
            guild_id=1,
            guild=SimpleNamespace(me=None),
            response=SimpleNamespace(defer=ignore, send_message=ignore),
            followup=SimpleNamespace(send=ignore),
        )

    # Linked once before, unlinked since: its old catch-up point is far in the past.
    await bot.store.set_last_seen(1, 100, 5)
    await link_add(interaction(900), channel(100), channel(201), "de", None)
    assert await bot.store.get_last_seen(100) == 900
    # A second link of a source that is in use keeps its catch-up point.
    await bot.store.set_last_seen(1, 100, 950)
    await link_add(interaction(990), channel(100), channel(202), "fr", None)
    assert await bot.store.get_last_seen(100) == 950
    assert len(await bot.store.links_for_source(100)) == 2
    await bot.close()


def test_format_links():
    links = [Link(1, 100, 202, "fr", 5), Link(1, 100, 201, "de", None), Link(1, 300, 301, "ja", None)]
    assert format_links(links, {100: None, 300: "en"}) == (
        "<#100> (source language: auto)\n→ <#201> German\n→ <#202> French, pings <@&5>\n\n"
        "<#300> (source language: English)\n→ <#301> Japanese"
    )


def test_format_links_empty():
    assert format_links([], {}) == "No links yet."


def test_missing_target_permissions():
    assert missing_target_permissions(discord.Permissions.all()) == []
    perms = discord.Permissions(view_channel=True, send_messages=True, embed_links=True, attach_files=True)
    assert missing_target_permissions(perms) == ["Manage Webhooks", "Manage Messages"]
    assert len(missing_target_permissions(discord.Permissions.none())) == 6


def test_language_choices():
    assert language_choices("germ")[0] == ("German (de)", "de")
    assert len(language_choices("")) == 25


def test_language_choices_with_auto_first():
    choices = language_choices("", with_auto=True)
    assert choices[0] == ("Detect automatically", "auto") and len(choices) == 25
    assert language_choices("germ", with_auto=True)[0] == ("German (de)", "de")


def test_original_is_a_link_language():
    assert language_choices("orig", with_original=True)[0] == ("Original (no translation)", "original")
    assert format_links([Link(1, 100, 201, "original", None)], {100: None}).endswith("→ <#201> Original")
