"""Tests für die Discord-nahen, aber ohne Verbindung prüfbaren Teile von tickets_system."""
import asyncio
from types import SimpleNamespace

import discord
import pytest

import tickets_system as ts
from tickets_core import TicketStore


def fake_role(role_id=5, default=False, managed=False):
    return SimpleNamespace(
        id=role_id, mention=f"<@&{role_id}>", managed=managed, is_default=lambda: default
    )


def test_team_role_problem():
    assert ts.team_role_problem(fake_role(default=True)) == "❌ @everyone kann keine Team-Rolle sein."
    msg = ts.team_role_problem(fake_role(7, managed=True))
    assert msg.startswith("❌ <@&7> wird von Discord/einer Integration verwaltet")
    assert msg.endswith("kann keine Team-Rolle sein.")
    assert ts.team_role_problem(fake_role(8)) is None


@pytest.mark.parametrize("text,expected", [
    ("1", 1), ("50", 50), (" 12 ", 12), ("07", 7),
    ("0", None), ("51", None), ("", None), ("abc", None), ("-3", None), ("5.5", None),
    ("²", None), ("١٢", None), ("100", None),
])
def test_parse_limit(text, expected):
    assert ts.parse_limit(text) == expected


def fake_interaction(user_id, admin, owner_id=1, with_guild=True):
    guild = SimpleNamespace(owner_id=owner_id) if with_guild else None
    user = SimpleNamespace(id=user_id, guild_permissions=SimpleNamespace(administrator=admin))
    return SimpleNamespace(user=user, guild=guild)


def test_is_config_admin():
    assert ts.is_config_admin(fake_interaction(2, admin=True))           # Administrator
    assert ts.is_config_admin(fake_interaction(1, admin=False))          # Owner ohne Admin-Recht
    assert not ts.is_config_admin(fake_interaction(2, admin=False))      # sonst niemand
    assert not ts.is_config_admin(fake_interaction(1, admin=False, with_guild=False))


def test_is_team_ignores_default_role_id(tmp_path, monkeypatch):
    store = TicketStore(tmp_path / "tickets.json")
    monkeypatch.setattr(ts, "store", store)
    guild = SimpleNamespace(id=100)
    everyone = SimpleNamespace(id=100)  # die @everyone-Rolle hat die Guild-ID und steckt in member.roles
    team = SimpleNamespace(id=200)
    plain = SimpleNamespace(guild=guild, roles=[everyone], guild_permissions=SimpleNamespace(administrator=False))
    member = SimpleNamespace(guild=guild, roles=[everyone, team], guild_permissions=SimpleNamespace(administrator=False))
    admin = SimpleNamespace(guild=guild, roles=[everyone], guild_permissions=SimpleNamespace(administrator=True))
    ticket = {"category": "general"}

    store.set_roles("general", 100)  # fälschlich @everyone gespeichert
    assert not ts.is_team(plain, ticket)
    assert not ts.is_team(member, ticket)
    assert ts.is_team(admin, ticket)

    store.set_roles("general", 200)
    assert not ts.is_team(plain, ticket)
    assert ts.is_team(member, ticket)


def test_ticket_overwrites_default_role_deny_never_replaced():
    class Key:  # wie Discord-Objekte hashbar (SimpleNamespace ist es nicht)
        pass

    default, me, user, team = Key(), Key(), Key(), Key()
    guild = SimpleNamespace(default_role=default, me=me)

    normal = ts.ticket_overwrites(guild, user, team)
    assert normal[default].view_channel is False
    assert len(normal) == 4

    # Selbst wenn die Team-Rolle die Standardrolle wäre: das Verbot bleibt.
    broken = ts.ticket_overwrites(guild, user, default)
    assert broken[default].view_channel is False


def test_is_ticket_channel_by_category_or_topic(monkeypatch):
    monkeypatch.setattr(ts, "cfg_category_id", lambda: 10)
    assert ts.is_ticket_channel(SimpleNamespace(category_id=10, topic=None))
    assert ts.is_ticket_channel(SimpleNamespace(category_id=99, topic="#T-ABCDEFGHJK"))
    assert not ts.is_ticket_channel(SimpleNamespace(category_id=99, topic="allgemein"))
    assert not ts.is_ticket_channel(SimpleNamespace(category_id=99, topic=None))
    assert not ts.is_ticket_channel(SimpleNamespace(category_id=None))


def test_config_views_layout():
    async def build():
        config = ts.ConfigView(owner_id=1)
        channels = ts.ChannelsView(config)
        roles = ts.RolesView(config)
        return config, channels, roles

    config, channels, roles = asyncio.run(build())
    assert [(b.label, b.row) for b in config.children] == [
        ("Rollen", 0), ("Kanäle", 0), ("Limits", 0), ("Support-Zeiten", 0),
        ("Panel neu posten", 1), ("Status aktualisieren", 1),
    ]
    assert [(c.key, c.row, c.channel_types) for c in channels.children] == [
        ("category_id", 0, [discord.ChannelType.category]),
        ("panel_channel_id", 1, [discord.ChannelType.text]),
        ("status_channel_id", 2, [discord.ChannelType.text]),
        ("feedback_channel_id", 3, [discord.ChannelType.text]),
        ("waiting_room_id", 4, [discord.ChannelType.voice]),
    ]
    assert all(c.min_values == 1 and c.max_values == 1 for c in channels.children)
    assert [type(c) for c in roles.children] == [ts._RoleSetting, ts._RoleSetting]
    assert [c.placeholder for c in roles.children] == ["Support-Rolle wählen …", "Leitungs-Rolle wählen …"]


def test_child_views_disable_selects_on_timeout():
    edits = []

    async def run():
        config = ts.ConfigView(owner_id=1)
        for view in (ts.RolesView(config), ts.ChannelsView(config)):
            async def edit_original_response(**kw):
                edits.append(kw)

            view.origin = SimpleNamespace(edit_original_response=edit_original_response)
            await view.on_timeout()
            assert all(child.disabled for child in view.children)

    asyncio.run(run())
    assert len(edits) == 2


def test_child_view_timeout_ignores_http_errors():
    async def run():
        config = ts.ConfigView(owner_id=1)
        view = ts.RolesView(config)

        async def edit_original_response(**kw):
            raise discord.HTTPException(SimpleNamespace(status=404, reason="gone"), "gone")

        view.origin = SimpleNamespace(edit_original_response=edit_original_response)
        await view.on_timeout()  # darf nicht werfen

    asyncio.run(run())


# --- Status-Embed (Look des bisherigen PowerBot-Status) -----------------------------------
from datetime import datetime  # noqa: E402

from tickets_core import VIENNA  # noqa: E402


def status_guild(role=None, icon=True):
    return SimpleNamespace(
        name="New Wien Rp",
        icon=SimpleNamespace(url="https://cdn.example/icon.png") if icon else None,
        get_role=lambda role_id: role if role is not None and role.id == role_id else None,
    )


def team_role(member_count=2, role_id=5):
    role = fake_role(role_id)
    role.members = [SimpleNamespace(mention=f"<@{i}>") for i in range(1, member_count + 1)]
    return role


FRIDAY_EVENING = datetime(2026, 11, 27, 22, 0, 0, tzinfo=VIENNA)  # Freitag ist bis 00:00 Support-Zeit


def test_percent_text():
    assert ts._percent_text(0) == "0,0 %"
    assert ts._percent_text(40) == "40,0 %"
    assert ts._percent_text(100) == "100,0 %"


def test_status_embed_matches_powerbot_layout(tmp_path, monkeypatch):
    monkeypatch.setattr(ts, "store", TicketStore(tmp_path / "tickets.json"))
    ts.store.set_roles("general", 5)
    embed = ts.status_embed(status_guild(team_role()), now=FRIDAY_EVENING)

    assert embed.title == "🎫 New Wien Rp | Support-Infos:"
    assert embed.color.value == ts.STATUS_COLOR
    assert embed.thumbnail.url == "https://cdn.example/icon.png"
    assert embed.footer.text == "powered by Wien RP Bot | Zuletzt aktualisiert: 27.11.2026 22:00:00"
    text = embed.description
    assert "👥 **Support Rolle:**\n<@&5>" in text
    assert "⏱️ **Support Auslastung:**" in text
    assert "📶 • Allgemeines Ticket `0,0 %`" in text
    assert "📶 • Leitungsebene `0,0 %`" in text
    assert "🧑‍💼 **__TEAM:__**\n<@1>, <@2>" in text
    assert f"📋 **VOICE-SUPPORT:**\n🔊 <#{ts.cfg_waiting_room_id()}> 🟢" in text
    assert "⏱️ **Montag:** 16:00–20:00 Uhr" in text
    assert "⏱️ **Freitag:** 16:00–00:00 Uhr" in text
    assert "⏱️ **Sonntag:** 08:00–20:00 Uhr" in text
    assert len(text) < 4096


def test_status_embed_without_role_icon_and_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(ts, "store", TicketStore(tmp_path / "tickets.json"))
    embed = ts.status_embed(status_guild(icon=False), now=datetime(2026, 11, 23, 10, 0, tzinfo=VIENNA))  # Mo 10:00
    assert "noch nicht eingerichtet" in embed.description
    assert "**__TEAM:__**\n—" in embed.description
    assert "🔴" in embed.description  # Montag erst ab 16:00
    assert embed.thumbnail.url is None


def test_status_embed_caps_team_list(tmp_path, monkeypatch):
    monkeypatch.setattr(ts, "store", TicketStore(tmp_path / "tickets.json"))
    ts.store.set_roles("general", 5)
    embed = ts.status_embed(status_guild(team_role(member_count=ts.MAX_TEAM_LISTED + 3)), now=FRIDAY_EVENING)
    assert "+3 weitere" in embed.description
    assert f"<@{ts.MAX_TEAM_LISTED}>" in embed.description
    assert f"<@{ts.MAX_TEAM_LISTED + 1}>" not in embed.description


def test_status_embed_ignores_everyone_role(tmp_path, monkeypatch):
    monkeypatch.setattr(ts, "store", TicketStore(tmp_path / "tickets.json"))
    ts.store.set_roles("general", 5)
    everyone = fake_role(5, default=True)
    everyone.members = [SimpleNamespace(mention="<@1>")]
    embed = ts.status_embed(status_guild(everyone), now=FRIDAY_EVENING)
    assert "noch nicht eingerichtet" in embed.description
    assert "<@1>" not in embed.description


def test_is_status_embed():
    assert ts.is_status_embed(discord.Embed(title="🎫 New Wien Rp | Support-Infos:"))
    assert ts.is_status_embed(discord.Embed(title="🎫 Support-Infos"))  # erste Version
    assert not ts.is_status_embed(discord.Embed(title=ts.TICKET_PANEL_TITLE))
    assert not ts.is_status_embed(discord.Embed())
