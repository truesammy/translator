import asyncio
from types import SimpleNamespace

import discord
import pytest

from translator_bot.db import Store
from translator_bot.discord_io import DiscordPoster, button_view, data_to_embed, embed_to_data, sanitize_username, snapshot
from translator_bot.flags import flag_id, translate_id
from translator_bot.models import Attachment, OutgoingPart
from translator_bot.relay import MessageGone


@pytest.mark.parametrize(
    "raw,expected",
    [("Mika", "Mika"), ("  ", "Unknown"), ("", "Unknown"), ("x" * 100, "x" * 80), ("  Mika  ", "Mika")],
)
def test_sanitize_username(raw, expected):
    assert sanitize_username(raw) == expected


@pytest.mark.parametrize("raw", ["Discord Mod", "clyde", "DISCORD", "d" * 75 + "discord"])
def test_sanitize_username_breaks_reserved_words(raw):
    out = sanitize_username(raw).lower()
    assert "discord" not in out and "clyde" not in out and 0 < len(out) <= 80


def test_embed_round_trip():
    embed = discord.Embed(title="T", description="D", color=0x00FF00, url="https://u")
    embed.add_field(name="N", value="V", inline=True)
    embed.add_field(name="N2", value="V2", inline=False)
    embed.set_footer(text="F", icon_url="https://f")
    embed.set_author(name="A", url="https://a", icon_url="https://ai")
    embed.set_image(url="https://i")
    embed.set_thumbnail(url="https://t")
    assert data_to_embed(embed_to_data(embed)).to_dict() == embed.to_dict()


def test_embed_without_optional_parts():
    assert data_to_embed(embed_to_data(discord.Embed())).to_dict() == discord.Embed().to_dict()


def test_embed_data_holds_plain_values():
    data = embed_to_data(discord.Embed(title="T", color=0x00FF00))
    assert (data.title, data.color, data.description, data.fields) == ("T", 0x00FF00, None, ())


def fake_message(*, from_bot=False, **overrides):
    author = SimpleNamespace(display_name="Mika", display_avatar=SimpleNamespace(url="https://a"), bot=from_bot)
    values = dict(
        id=1,
        guild=SimpleNamespace(id=1),
        channel=SimpleNamespace(id=100),
        author=author,
        content="hi",
        embeds=[],
        attachments=[],
        webhook_id=None,
        mention_everyone=False,
        role_mentions=[],
        mentions=[],
        message_snapshots=[],
        flags=SimpleNamespace(suppress_notifications=False),
    )
    return SimpleNamespace(**{**values, **overrides})


def test_snapshot_basics():
    msg = snapshot(fake_message(webhook_id=7), own_webhook_ids={7})
    assert (msg.id, msg.guild_id, msg.channel_id, msg.author_name, msg.content) == (1, 1, 100, "Mika", "hi")
    assert msg.from_own_webhook and not msg.mention_everyone and msg.role_mention_ids == ()


def test_snapshot_ignores_embeds_on_user_messages():
    # People cannot send embeds, so an embed on their message is a link preview.
    message = fake_message(content="https://x.com/a/status/1", embeds=[discord.Embed(title="Tweet")])
    assert snapshot(message, own_webhook_ids=set()).embeds == ()


def test_snapshot_keeps_embeds_of_bots():
    message = fake_message(from_bot=True, content="", embeds=[discord.Embed(title="News")])
    assert [e.title for e in snapshot(message, own_webhook_ids=set()).embeds] == ["News"]


def test_snapshot_drops_bot_embed_that_previews_a_link_in_the_text():
    preview = discord.Embed(title="Tweet", url="https://x.com/a/status/1")
    message = fake_message(from_bot=True, content="see https://x.com/a/status/1", embeds=[preview])
    assert snapshot(message, own_webhook_ids=set()).embeds == ()


def test_snapshot_records_what_really_pinged():
    message = fake_message(
        mention_everyone=True, role_mentions=[SimpleNamespace(id=7)], mentions=[SimpleNamespace(id=9)]
    )
    msg = snapshot(message, own_webhook_ids=set())
    assert msg.mention_everyone and msg.role_mention_ids == (7,) and msg.user_mention_ids == (9,)


def test_snapshot_of_a_forwarded_message_shows_what_it_forwards():
    forwarded = SimpleNamespace(
        content="news", embeds=[discord.Embed(title="Card")], attachments=[SimpleNamespace(filename="a.png", url="u", size=1)]
    )
    msg = snapshot(fake_message(content="", message_snapshots=[forwarded]), own_webhook_ids=set())
    assert (msg.content, [e.title for e in msg.embeds], [a.filename for a in msg.attachments]) == ("news", ["Card"], ["a.png"])


def test_snapshot_keeps_a_message_silent():
    message = fake_message(flags=SimpleNamespace(suppress_notifications=True))
    assert snapshot(message, own_webhook_ids=set()).silent


@pytest.mark.parametrize("raw", ["everyone", "Here"])
def test_sanitize_username_breaks_forbidden_names(raw):
    assert sanitize_username(raw).lower() != raw.lower()


def not_found():
    return discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), {"code": 10015, "message": "Unknown"})


class FakeWebhook:
    def __init__(self, webhook_id, *, gone=False):
        self.id, self.token, self.gone = webhook_id, f"token{webhook_id}", gone

    async def send(self, content=None, **options):
        if self.gone:
            raise not_found()
        return SimpleNamespace(id=55)

    async def edit_message(self, message_id, **options):
        raise not_found()


@pytest.fixture
async def poster(monkeypatch):
    store = await Store.open(":memory:")
    await store.set_webhook(1, 201, 1, "token1")
    created = []

    async def create_webhook(name):
        await asyncio.sleep(0)  # a real request: others run meanwhile
        created.append(FakeWebhook(2 + len(created)))
        return created[-1]

    channel = SimpleNamespace(id=201, guild=SimpleNamespace(id=1, filesize_limit=10**7), create_webhook=create_webhook)
    # A stored webhook is the one that was deleted in Discord.
    monkeypatch.setattr(discord.Webhook, "partial", lambda *args, **kwargs: FakeWebhook(args[0], gone=args[0] == 1))
    yield SimpleNamespace(
        poster=DiscordPoster(SimpleNamespace(get_channel=lambda channel_id: channel), store),
        store=store,
        channel=channel,
        created=created,
    )
    await store.close()


PART = OutgoingPart("hi", (), (), True)


async def test_send_makes_a_new_webhook_when_ours_was_deleted(poster):
    assert await poster.poster.send(201, "Mika", None, PART) == 55
    assert await poster.store.get_webhook(201) == (2, "token2")


async def test_posts_racing_for_a_new_webhook_make_only_one(poster):
    await poster.store.delete_webhook(201)
    first, second = await asyncio.gather(
        poster.poster.ensure_webhook(poster.channel), poster.poster.ensure_webhook(poster.channel)
    )
    assert len(poster.created) == 1 and first.id == second.id == 2


async def test_big_attachments_become_links_even_where_uploads_are_allowed(poster):
    poster.channel.guild.filesize_limit = 100 * 1024 * 1024  # a boosted server
    files = (Attachment("clip.mp4", "https://cdn/clip.mp4", 30 * 1024 * 1024),)
    content, uploads = await poster.poster._content_and_files(
        OutgoingPart("hi", (), files, True), poster.channel, upload=True
    )
    assert content == "hi\nhttps://cdn/clip.mp4" and uploads == []


async def test_uploads_of_one_message_share_25_mib(poster):
    poster.channel.guild.filesize_limit = 100 * 1024 * 1024

    async def download(url):
        return b"x"

    poster.poster._download = download
    files = tuple(Attachment(f"{i}.mp4", f"https://cdn/{i}.mp4", 10 * 1024 * 1024) for i in range(3))
    content, uploads = await poster.poster._content_and_files(
        OutgoingPart("hi", (), files, True), poster.channel, upload=True
    )
    assert len(uploads) == 2 and content == "hi\nhttps://cdn/2.mp4"
    # An edit links the same one again, without uploading anything.
    assert await poster.poster._content_and_files(
        OutgoingPart("hi", (), files, True), poster.channel, upload=False
    ) == (content, [])


async def test_a_post_that_found_our_webhook_gone_keeps_a_newer_one(poster):
    await poster.store.set_webhook(1, 201, 3, "token3")  # made meanwhile by another post
    await poster.store.delete_webhook(201, 1)
    assert await poster.store.get_webhook(201) == (3, "token3")


async def test_edit_of_a_message_that_is_gone_raises_message_gone(poster):
    with pytest.raises(MessageGone):
        await poster.poster.edit(201, 5, PART)


async def test_button_view():
    assert button_view(()) is None
    view = button_view((translate_id(1, 2), flag_id(1, 2, "haw")))
    assert [(b.custom_id, str(b.emoji) if b.emoji else None, b.label) for b in view.children] == [
        ("translate:1:2", "🌐", "Translate"),
        ("flag:1:2:haw", None, "Hawaiian"),
    ]
    assert view.is_finished()  # not kept in memory per message
