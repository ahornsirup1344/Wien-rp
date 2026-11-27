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
