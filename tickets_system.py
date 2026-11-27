"""Ticket-System: Panel mit Kategorie-Dropdown und Ticket-Kanäle pro Mitglied."""
import asyncio
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import tasks

from tickets_core import (
    CATEGORIES,
    DEFAULT_HOURS,
    LIMIT_MAX,
    LIMIT_MIN,
    VIENNA,
    TicketStore,
    channel_name_for,
    format_duration,
    hours_to_text,
    is_support_time,
    load_percent,
    new_case_id,
    parse_hours,
    support_hours_lines,
    waiting_room_name,
)

PURPLE = 0x8B3DFF

# --- IDs (aus dem Server ausgelesen, per Umgebungsvariable überschreibbar) ---------
GUILD_ID = int(os.environ.get("TICKET_GUILD_ID", "1513926559252218069"))
TICKET_CATEGORY_ID = int(os.environ.get("TICKET_CATEGORY_ID", "1513926562318123130"))  # Kategorie "Support"
TICKET_PANEL_CHANNEL_ID = int(os.environ.get("TICKET_PANEL_CHANNEL_ID", "1513926562318123131"))
STATUS_CHANNEL_ID = int(os.environ.get("TICKET_STATUS_CHANNEL_ID", "1517600744277278822"))
FEEDBACK_CHANNEL_ID = int(os.environ.get("TICKET_FEEDBACK_CHANNEL_ID", "1518989075070193934"))
WAITING_ROOM_CHANNEL_ID = int(os.environ.get("TICKET_WAITING_ROOM_ID", "1513926562318123132"))
# Das sind nur die Standardwerte: zur Laufzeit gelten die per /ticket-config gespeicherten (cfg_*-Funktionen).

TICKET_PANEL_TITLE = "🎫 SUPPORT"
STATUS_TITLE_SUFFIX = "| Support-Infos:"  # Titel: "🎫 <Servername> | Support-Infos:"
_LEGACY_STATUS_TITLE = "🎫 Support-Infos"  # Titel der ersten Version, wird weiter erkannt
STATUS_COLOR = 0x2F6FEB  # Blau wie das bisherige Support-Status-Embed
STATUS_INTERVAL_MINUTES = 5
MAX_TEAM_LISTED = 15
BANNER = Path(__file__).parent / "assets" / "support.png"
STATUS_BANNER = Path(__file__).parent / "assets" / "status.png"  # optionales Bild unten im Status-Embed

# Pfad per Umgebungsvariable TICKETS_DATA_PATH änderbar (Standard: data/tickets.json).
# Achtung bei Altare: Dateien im Projektordner werden bei einem Deployment ersetzt.
# Für dauerhafte Rollen und offene Tickets TICKETS_DATA_PATH auf einen persistenten Speicher zeigen lassen.
store = TicketStore(Path(os.environ.get("TICKETS_DATA_PATH", Path(__file__).parent / "data" / "tickets.json")))



# --- Laufzeit-Einstellungen: gespeicherter Wert, sonst Standard -----------------------
def cfg_category_id() -> int:
    return store.get_setting("category_id", TICKET_CATEGORY_ID)


def cfg_panel_channel_id() -> int:
    return store.get_setting("panel_channel_id", TICKET_PANEL_CHANNEL_ID)


def cfg_status_channel_id() -> int:
    return store.get_setting("status_channel_id", STATUS_CHANNEL_ID)


def cfg_feedback_channel_id() -> int:
    return store.get_setting("feedback_channel_id", FEEDBACK_CHANNEL_ID)


def cfg_waiting_room_id() -> int:
    return store.get_setting("waiting_room_id", WAITING_ROOM_CHANNEL_ID)


def cfg_limit(category_key: str) -> int:
    return store.limit_for(category_key)


def cfg_hours():
    """Gespeicherte Supportzeiten oder None (= Standardzeiten)."""
    return store.get_setting("hours")


def team_role_problem(role) -> str | None:
    """Warum die Rolle keine Team-Rolle sein darf (@everyone, von Discord/Integration verwaltet), sonst None."""
    if role.is_default():
        return "❌ @everyone kann keine Team-Rolle sein."
    if role.managed:
        return f"❌ {role.mention} wird von Discord/einer Integration verwaltet und kann keine Team-Rolle sein."
    return None


def ticket_overwrites(guild, user, role) -> dict:
    """Rechte für einen Ticket-Kanal. Das Verbot für @everyone steht zuletzt, damit kein Eintrag
    (auch nicht eine fälschlich gesetzte Team-Rolle) es ersetzen kann."""
    view_perms = dict(view_channel=True, send_messages=True, read_message_history=True, attach_files=True)
    overwrites = {
        user: discord.PermissionOverwrite(**view_perms),
        role: discord.PermissionOverwrite(**view_perms),
        guild.me: discord.PermissionOverwrite(**view_perms, manage_channels=True, embed_links=True),
    }
    overwrites[guild.default_role] = discord.PermissionOverwrite(view_channel=False)
    return overwrites


def is_ticket_channel(channel) -> bool:
    """Ticket-Kanal an der Support-Kategorie oder (auch nach einem Kategoriewechsel) am Topic '#T-…'."""
    topic = getattr(channel, "topic", None) or ""
    return getattr(channel, "category_id", None) == cfg_category_id() or topic.startswith("#T-")


# Prüfung, Kanalerstellung und Speichern müssen zusammen passieren, sonst entstehen
# bei zwei schnellen Klicks zwei Tickets.
_create_lock = asyncio.Lock()
_status_lock = asyncio.Lock()


def _banner_file() -> discord.File | None:
    # Pro Nachricht ein neues File-Objekt; fehlt das Bild, wird ohne Banner gesendet.
    if not BANNER.exists():
        return None
    return discord.File(BANNER, filename=BANNER.name)


# --- Embeds ----------------------------------------------------------------------
def panel_embed(ticket_store: TicketStore) -> discord.Embed:
    embed = discord.Embed(
        title=TICKET_PANEL_TITLE,
        description=(
            "Hallo und willkommen im Support von **Wien RP**! 🇦🇹\n"
            "Bitte wähle unten die passende Kategorie für dein Anliegen.\n\n"
            "📎 Hänge bitte Screenshots oder Videos an, wenn sie dein Anliegen verdeutlichen.\n\n"
            "Wir werden uns schnellstmöglich um dein Ticket kümmern."
        ),
        color=PURPLE,
    )
    lines = []
    for category in CATEGORIES.values():
        used = len(ticket_store.open_tickets(category.key))
        limit = cfg_limit(category.key)
        percent = load_percent(used, limit)
        lines.append(f"{category.label}: Verfügbar {used}/{limit} ({percent}%)")
    embed.add_field(name="Ticket Auslastung", value="\n".join(lines), inline=False)
    if BANNER.exists():
        embed.set_image(url=f"attachment://{BANNER.name}")
    embed.set_footer(text="Wien RP • Support")
    return embed


def panel_kwargs() -> dict:
    kwargs = {"embed": panel_embed(store), "view": TicketPanelView()}
    file = _banner_file()
    if file is not None:
        kwargs["file"] = file
    return kwargs


_TICKET_TITLES = {"general": "Allgemeiner Support", "lead": "Leitungsebene Support"}


def ticket_embed(ticket: dict, guild) -> discord.Embed:
    category = CATEGORIES.get(ticket["category"])
    embed = discord.Embed(
        title=_TICKET_TITLES.get(ticket["category"], "Support"),
        description=(
            "Willkommen in deinem Ticket! 🇦🇹\n"
            "Bitte beschreibe dein Anliegen so genau wie möglich und hänge bei Bedarf "
            "Screenshots oder Videos an. Das Team meldet sich schnellstmöglich bei dir."
        ),
        color=PURPLE,
    )
    embed.add_field(name="CaseID", value=ticket["case_id"], inline=True)
    embed.add_field(name="Kategorie", value=category.label if category else ticket["category"], inline=True)
    embed.add_field(name="Ersteller", value=f"<@{ticket['user_id']}>", inline=True)
    if ticket.get("claimed_by"):
        embed.add_field(name="Bearbeiter", value=f"<@{ticket['claimed_by']}>", inline=True)
    embed.set_footer(text="Wien RP • Support")
    return embed


def _prune_stale(guild) -> None:
    """Entfernt Tickets, deren Kanal nicht mehr existiert, mit nur einem Schreibvorgang.

    Tut nichts, solange der Cache der Guild nicht verlässlich ist (Server nicht verfügbar,
    keine Kanäle, Support-Kategorie fehlt), sonst würde ein Cache-Aussetzer alle Tickets löschen."""
    if guild.unavailable or not guild.channels:
        return
    if not isinstance(guild.get_channel(cfg_category_id()), discord.CategoryChannel):
        return
    stale = [t["channel_id"] for t in store.open_tickets() if guild.get_channel(t["channel_id"]) is None]
    if not stale:
        return
    try:
        removed = store.remove_many(stale)
        print(f"[tickets] {removed} verwaiste(s) Ticket(s) aufgeräumt.", flush=True)
    except OSError as exc:
        print(f"[tickets] Aufräumen fehlgeschlagen: {exc}", flush=True)


async def refresh_panel(guild) -> None:
    """Aktualisiert die Auslastung im Ticket-Panel. Ein Fehler hier darf nie den Ablauf stören."""
    try:
        channel = guild.get_channel(cfg_panel_channel_id())
        me = guild.me
        if channel is None or me is None:
            return
        async for message in channel.history(limit=50):
            if (
                message.author.id == me.id
                and message.embeds
                and message.embeds[0].title == TICKET_PANEL_TITLE
            ):
                # Der Banner bleibt als Anhang erhalten, attachment://support.png wird weiter aufgelöst.
                await message.edit(embed=panel_embed(store))
                return
    except discord.Forbidden:
        print(f"[panel] Keine Berechtigung, das Panel in Kanal {cfg_panel_channel_id()} zu aktualisieren.", flush=True)
    except discord.HTTPException as exc:
        print(f"[panel] Panel konnte nicht aktualisiert werden: {exc}", flush=True)
    except Exception as exc:
        print(f"[panel] Panel-Aktualisierung fehlgeschlagen: {exc!r}", flush=True)


# --- Panel ------------------------------------------------------------------------
class TicketPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.select(
        custom_id="wienrp:ticket:category",
        placeholder="Wähle eine Kategorie …",
        min_values=1,
        max_values=1,
        options=[
            discord.SelectOption(label=c.label, description=c.description, value=c.key)
            for c in CATEGORIES.values()
        ],
    )
    async def choose(self, interaction: discord.Interaction, select: discord.ui.Select):
        try:
            await create_ticket(interaction, select.values[0])
        finally:
            # Auswahl zurücksetzen (Platzhalter) und Auslastung aktualisieren, in einer Bearbeitung.
            if interaction.message is not None:
                try:
                    await interaction.message.edit(embed=panel_embed(store), view=TicketPanelView())
                except discord.HTTPException:
                    pass


# --- Ticket erstellen ---------------------------------------------------------------
async def _reply(interaction: discord.Interaction, text: str) -> None:
    try:
        await interaction.followup.send(text, ephemeral=True)
    except discord.HTTPException as exc:
        print(f"[tickets] Antwort fehlgeschlagen: {exc}", flush=True)


async def create_ticket(interaction: discord.Interaction, category_key: str) -> None:
    guild = interaction.guild
    category = CATEGORIES.get(category_key)
    if guild is None or category is None:
        await interaction.response.send_message("❌ Das geht hier nicht.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)

    role_id = store.role_id(category_key)
    role = guild.get_role(role_id) if role_id is not None else None
    problem = team_role_problem(role) if role is not None else None
    if problem is not None:
        print(f"[tickets] Gespeicherte Team-Rolle {role_id} ({category_key}) ist ungültig: {problem}", flush=True)
        role = None
    if role is None:
        await _reply(interaction, "❌ Das Team ist noch nicht eingerichtet. Bitte melde das dem Team.")
        return
    category_id = cfg_category_id()
    parent = guild.get_channel(category_id)
    if not isinstance(parent, discord.CategoryChannel):
        print(f"[tickets] Support-Kategorie {category_id} nicht gefunden.", flush=True)
        await _reply(interaction, "❌ Die Support-Kategorie wurde nicht gefunden. Bitte melde das dem Team.")
        return

    user = interaction.user
    channel = None
    ticket = None
    async with _create_lock:
        _prune_stale(guild)  # Einträge ohne existierenden Kanal (von Hand gelöscht)

        open_in_category = store.open_tickets(category_key)
        own = next((t for t in open_in_category if t["user_id"] == user.id), None)
        if own is not None:
            await _reply(interaction, f"Du hast bereits ein offenes Ticket: <#{own['channel_id']}>")
            return
        limit = cfg_limit(category_key)
        if len(open_in_category) >= limit:
            await _reply(
                interaction,
                f"❌ Für diese Kategorie sind gerade keine Tickets verfügbar "
                f"({len(open_in_category)}/{limit}).",
            )
            return

        overwrites = ticket_overwrites(guild, user, role)
        case_id = new_case_id()
        try:
            channel = await guild.create_text_channel(
                channel_name_for(user.name, user.id),
                category=parent,
                overwrites=overwrites,
                topic=case_id,
                reason="Ticket erstellt",
            )
        except (discord.Forbidden, discord.HTTPException) as exc:
            print(f"[tickets] Kanal konnte nicht erstellt werden: {exc}", flush=True)
            await _reply(
                interaction, "❌ Ich darf hier gerade keinen Ticket-Kanal erstellen. Bitte melde das dem Team."
            )
            return

        ticket = {
            "case_id": case_id,
            "channel_id": channel.id,
            "user_id": user.id,
            "category": category_key,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "claimed_by": None,
        }
        try:
            store.add(ticket)
        except OSError as exc:
            print(f"[tickets] Ticket konnte nicht gespeichert werden: {exc}", flush=True)
            try:
                store.remove(channel.id)  # Speicher im Arbeitsspeicher wieder bereinigen
            except OSError:
                pass
            try:
                await channel.delete(reason="Ticket konnte nicht gespeichert werden")
            except discord.HTTPException:
                pass
            await _reply(interaction, "❌ Das Ticket konnte nicht gespeichert werden. Bitte melde das dem Team.")
            return

    try:
        await channel.send(
            content=f"{user.mention} {role.mention}",
            embed=ticket_embed(ticket, guild),
            view=TicketView(),
            allowed_mentions=discord.AllowedMentions(everyone=False, roles=[role], users=[user]),
        )
    except (discord.Forbidden, discord.HTTPException) as exc:
        print(f"[tickets] Ticket-Nachricht fehlgeschlagen in {channel.id}: {exc}", flush=True)
    await _reply(interaction, f"✅ Dein Ticket wurde erstellt: {channel.mention}")
    await refresh_panel(guild)


# --- Ticket-Buttons, Schließen und Bewertung -------------------------------------------
MSG_GONE = "❌ Dieses Ticket ist nicht mehr im System."
MSG_ALREADY_CLOSING = "Das Ticket wird bereits geschlossen."
RATING_TIMEOUT = 300  # Sekunden, bis ohne Bewertung geschlossen wird
DELETE_DELAY = 5  # Sekunden zwischen Abschlussmeldung und Löschen

# Kanäle mit offener Schließungs-Anfrage bzw. laufendem Schließen. Gehen bei einem
# Neustart verloren, das ist in Ordnung.
_pending_requests: set[int] = set()
_closing: set[int] = set()


def is_team(member, ticket: dict) -> bool:
    """Team der Ticket-Kategorie oder Administrator."""
    if member.guild_permissions.administrator:
        return True
    role_id = store.role_id(ticket["category"])
    # @everyone hat die Guild-ID und steckt in jedem member.roles: nie als Team-Rolle werten.
    return (
        role_id is not None
        and role_id != member.guild.id
        and any(role.id == role_id for role in member.roles)
    )


async def _say(interaction: discord.Interaction, text: str, **kwargs) -> None:
    """Ephemere Antwort, egal ob die Interaktion schon beantwortet wurde."""
    try:
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True, **kwargs)
        else:
            await interaction.response.send_message(text, ephemeral=True, **kwargs)
    except discord.HTTPException as exc:
        print(f"[tickets] Antwort fehlgeschlagen: {exc}", flush=True)


def _begin_close(channel_id: int) -> bool:
    """Markiert den Kanal als 'wird geschlossen'. False, wenn das schon läuft."""
    if channel_id in _closing:
        return False
    _closing.add(channel_id)
    _pending_requests.discard(channel_id)
    return True


def _stars(rating: int) -> str:
    return f"{'⭐' * rating} ({rating})"


def _parse_created(value: str) -> datetime:
    created = datetime.fromisoformat(value)
    return created if created.tzinfo else created.replace(tzinfo=timezone.utc)


def feedback_embed(ticket: dict, rating: int) -> discord.Embed:
    now = datetime.now(timezone.utc)
    try:
        seconds = int((now - _parse_created(ticket["created_at"])).total_seconds())
        duration = format_duration(seconds)
    except (KeyError, TypeError, ValueError):
        duration = "unbekannt"
    category = CATEGORIES.get(ticket["category"])
    embed = discord.Embed(title="Eine neue Ticket Bewertung", color=PURPLE)
    embed.add_field(name="CaseID", value=ticket["case_id"], inline=True)
    embed.add_field(name="Ersteller", value=f"<@{ticket['user_id']}>", inline=True)
    embed.add_field(name="Bewertung", value=_stars(rating), inline=True)
    embed.add_field(name="Bearbeitungszeit", value=duration, inline=True)
    embed.add_field(name="Wann?", value=f"<t:{int(now.timestamp())}:F>", inline=True)
    embed.add_field(
        name="Ticket Kategorie", value=category.label if category else ticket["category"], inline=True
    )
    embed.set_footer(text="Wien RP • Support")
    return embed


async def finish_ticket(channel, ticket: dict, rating: int | None) -> None:
    """Bewertung posten (falls vorhanden), Eintrag entfernen, Kanal nach kurzer Pause löschen."""
    if rating is not None:
        feedback_id = cfg_feedback_channel_id()
        feedback = channel.guild.get_channel(feedback_id)
        if feedback is None:
            print(f"[tickets] Feedback-Kanal {feedback_id} nicht gefunden.", flush=True)
        else:
            try:
                await feedback.send(embed=feedback_embed(ticket, rating))
            except (discord.Forbidden, discord.HTTPException) as exc:
                print(f"[tickets] Bewertung konnte nicht gepostet werden: {exc}", flush=True)
    try:
        store.remove(channel.id)
    except OSError as exc:
        print(f"[tickets] Ticket konnte nicht aus dem Speicher entfernt werden: {exc}", flush=True)
    _pending_requests.discard(channel.id)
    _closing.discard(channel.id)
    await refresh_panel(channel.guild)
    try:
        await channel.send(f"🗑️ Dieses Ticket wird in {DELETE_DELAY} Sekunden gelöscht.")
    except (discord.Forbidden, discord.HTTPException) as exc:
        print(f"[tickets] Abschlussmeldung fehlgeschlagen in {channel.id}: {exc}", flush=True)
    await asyncio.sleep(DELETE_DELAY)
    try:
        await channel.delete(reason="Ticket geschlossen")
    except (discord.Forbidden, discord.HTTPException) as exc:
        print(f"[tickets] Kanal {channel.id} konnte nicht gelöscht werden: {exc}", flush=True)


class _StarButton(discord.ui.Button):
    def __init__(self, stars: int):
        super().__init__(label=str(stars), emoji="⭐", style=discord.ButtonStyle.secondary)
        self.stars = stars

    async def callback(self, interaction: discord.Interaction):
        await self.view.rate(interaction, self.stars)


class RatingView(discord.ui.View):
    """Sterne-Auswahl für den Ersteller; ohne Klick wird nach dem Zeitlimit ohne Bewertung geschlossen."""

    def __init__(self, ticket: dict):
        super().__init__(timeout=RATING_TIMEOUT)
        self.ticket = ticket
        self.channel = None
        self._done = False
        for stars in range(1, 6):
            self.add_item(_StarButton(stars))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.ticket["user_id"]:
            await _say(interaction, "❌ Nur der Ersteller kann bewerten.")
            return False
        return True

    async def rate(self, interaction: discord.Interaction, stars: int) -> None:
        if self._done:
            await _say(interaction, MSG_ALREADY_CLOSING)
            return
        self._done = True
        self.stop()
        try:
            await interaction.response.edit_message(
                content=f"Danke für deine Bewertung: {_stars(stars)}", view=None
            )
        except discord.HTTPException as exc:
            print(f"[tickets] Bewertungs-Antwort fehlgeschlagen: {exc}", flush=True)
        await finish_ticket(interaction.channel or self.channel, self.ticket, stars)

    async def on_timeout(self) -> None:
        if self._done or self.channel is None:
            return
        self._done = True
        await finish_ticket(self.channel, self.ticket, None)


async def start_close(interaction: discord.Interaction, ticket: dict) -> None:
    """Fragt den Ersteller nach einer Bewertung. Der Kanal muss vorher mit _begin_close markiert sein."""
    view = RatingView(ticket)
    view.channel = interaction.channel
    text = f"🔒 Das Ticket wird geschlossen. <@{ticket['user_id']}>, bitte bewerte den Support."
    try:
        if interaction.response.is_done():
            await interaction.followup.send(text, view=view)
        else:
            await interaction.response.send_message(text, view=view)
    except (discord.Forbidden, discord.HTTPException) as exc:
        print(f"[tickets] Bewertungs-Abfrage fehlgeschlagen in {ticket['channel_id']}: {exc}", flush=True)
        _closing.discard(ticket["channel_id"])


class TicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def _close_ghost(self, interaction: discord.Interaction) -> None:
        """Ticket-Kanal ohne Speichereintrag (z. B. nach einem Deploy): nur Admins dürfen ihn löschen."""
        channel = interaction.channel
        perms = getattr(interaction.user, "guild_permissions", None)
        is_admin = perms is not None and perms.administrator
        if channel is None or not is_ticket_channel(channel) or not is_admin:
            await _say(interaction, MSG_GONE)
            return
        await _say(interaction, "Dieses Ticket ist nicht mehr im System. Der Kanal wird in 5 Sekunden gelöscht.")
        await asyncio.sleep(5)
        try:
            await channel.delete(reason="Ticket ohne Eintrag von Admin geschlossen")
        except (discord.Forbidden, discord.HTTPException) as exc:
            print(f"[tickets] Kanal {channel.id} konnte nicht gelöscht werden: {exc}", flush=True)

    @discord.ui.button(
        label="Schließen", emoji="❌", style=discord.ButtonStyle.danger, custom_id="wienrp:ticket:close"
    )
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket = store.get_by_channel(interaction.channel_id)
        if ticket is None:
            await self._close_ghost(interaction)
            return
        if not is_team(interaction.user, ticket):
            if interaction.user.id == ticket["user_id"]:
                await _say(
                    interaction,
                    "Du kannst diese Aktion nicht ausführen, weil du der Ticket Ersteller bist. "
                    "Nutze die Schließungs-Anfrage.",
                )
            else:
                await _say(interaction, "❌ Nur das Team kann Tickets schließen.")
            return
        if not _begin_close(ticket["channel_id"]):
            await _say(interaction, MSG_ALREADY_CLOSING)
            return
        await start_close(interaction, ticket)

    @discord.ui.button(
        label="Übernehmen", emoji="✅", style=discord.ButtonStyle.success, custom_id="wienrp:ticket:claim"
    )
    async def claim(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket = store.get_by_channel(interaction.channel_id)
        if ticket is None:
            await _say(interaction, MSG_GONE)
            return
        if not is_team(interaction.user, ticket):
            await _say(interaction, "❌ Nur das Team kann Tickets übernehmen.")
            return
        if ticket.get("claimed_by"):
            await _say(interaction, f"Dieses Ticket hat bereits <@{ticket['claimed_by']}> übernommen.")
            return
        ticket["claimed_by"] = interaction.user.id
        try:
            store.save()
        except OSError as exc:
            print(f"[tickets] Übernahme konnte nicht gespeichert werden: {exc}", flush=True)
        try:
            await interaction.response.edit_message(embed=ticket_embed(ticket, interaction.guild))
        except discord.HTTPException as exc:
            print(f"[tickets] Ticket-Nachricht konnte nicht aktualisiert werden: {exc}", flush=True)
            await _say(interaction, "Übernommen, aber die Anzeige konnte nicht aktualisiert werden.")
        try:
            await interaction.followup.send(
                f"✅ {interaction.user.mention} hat das Ticket übernommen.",
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException as exc:
            print(f"[tickets] Übernahme-Hinweis fehlgeschlagen: {exc}", flush=True)

    @discord.ui.button(
        label="Schließungs-Anfrage",
        emoji="🔔",
        style=discord.ButtonStyle.primary,
        custom_id="wienrp:ticket:request_close",
    )
    async def request_close(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket = store.get_by_channel(interaction.channel_id)
        if ticket is None:
            await _say(interaction, MSG_GONE)
            return
        if interaction.user.id != ticket["user_id"]:
            await _say(interaction, "❌ Nur der Ersteller kann eine Schließungs-Anfrage stellen.")
            return
        if ticket["channel_id"] in _closing:
            await _say(interaction, MSG_ALREADY_CLOSING)
            return
        if ticket["channel_id"] in _pending_requests:
            await _say(interaction, "Es gibt bereits eine offene Schließungs-Anfrage.")
            return
        _pending_requests.add(ticket["channel_id"])
        role_id = store.role_id(ticket["category"])
        role = interaction.guild.get_role(role_id) if role_id is not None else None
        if role is not None and team_role_problem(role) is not None:
            role = None  # nie @everyone oder eine verwaltete Rolle anpingen
        text = f"🔔 {interaction.user.mention} möchte das Ticket schließen."
        mentions = discord.AllowedMentions.none()
        if role is not None:
            text = f"{role.mention} {text}"
            mentions = discord.AllowedMentions(everyone=False, users=False, roles=[role])
        try:
            await interaction.response.send_message(text, view=CloseRequestView(), allowed_mentions=mentions)
        except (discord.Forbidden, discord.HTTPException) as exc:
            _pending_requests.discard(ticket["channel_id"])
            print(f"[tickets] Schließungs-Anfrage fehlgeschlagen in {ticket['channel_id']}: {exc}", flush=True)


class CloseRequestView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def _team_ticket(self, interaction: discord.Interaction) -> dict | None:
        ticket = store.get_by_channel(interaction.channel_id)
        if ticket is None:
            await _say(interaction, MSG_GONE)
            return None
        if not is_team(interaction.user, ticket):
            await _say(interaction, "❌ Nur das Team kann das entscheiden.")
            return None
        return ticket

    @discord.ui.button(
        label="Bestätigen", emoji="✅", style=discord.ButtonStyle.success, custom_id="wienrp:ticket:close_confirm"
    )
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket = await self._team_ticket(interaction)
        if ticket is None:
            return
        if not _begin_close(ticket["channel_id"]):
            await _say(interaction, MSG_ALREADY_CLOSING)
            return
        try:
            await interaction.response.edit_message(
                content=f"✅ Schließungs-Anfrage von {interaction.user.mention} bestätigt.",
                view=None,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException as exc:
            print(f"[tickets] Bestätigung konnte nicht angezeigt werden: {exc}", flush=True)
        await start_close(interaction, ticket)

    @discord.ui.button(
        label="Ablehnen", emoji="❌", style=discord.ButtonStyle.danger, custom_id="wienrp:ticket:close_deny"
    )
    async def deny(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket = await self._team_ticket(interaction)
        if ticket is None:
            return
        _pending_requests.discard(ticket["channel_id"])
        try:
            await interaction.response.edit_message(
                content=f"❌ Die Schließungs-Anfrage wurde von {interaction.user.mention} abgelehnt.",
                view=None,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException as exc:
            print(f"[tickets] Ablehnung konnte nicht angezeigt werden: {exc}", flush=True)


# --- Status (Support-Infos) und Warteraum ---------------------------------------------
def is_status_embed(embed: discord.Embed) -> bool:
    """Erkennt das Status-Embed des Bots (auch den Titel der ersten Version)."""
    title = embed.title or ""
    return title.endswith(STATUS_TITLE_SUFFIX) or title == _LEGACY_STATUS_TITLE


def _percent_text(percent: int) -> str:
    return f"{percent:.1f}".replace(".", ",") + " %"  # 0 -> "0,0 %"


_STATUS_SEPARATOR = "━━━━━━━━━━━━━━━━━━━━"


def status_embed(guild: discord.Guild, now: datetime | None = None) -> discord.Embed:
    """Support-Infos im Look des bisherigen PowerBot-Status (blau, Logo, Abschnitte mit Symbolen)."""
    now = now.astimezone(VIENNA) if now is not None else datetime.now(VIENNA)

    role_id = store.role_id("general")
    role = guild.get_role(role_id) if role_id is not None else None
    if role is not None and team_role_problem(role) is not None:
        role = None  # @everyone/verwaltete Rolle nicht anzeigen (und nicht alle Mitglieder als Team listen)

    lines = ["👥 **Support Rolle:**", role.mention if role else "noch nicht eingerichtet", ""]

    lines.append("⏱️ **Support Auslastung:**")
    for category in CATEGORIES.values():
        percent = load_percent(len(store.open_tickets(category.key)), cfg_limit(category.key))
        lines.append(f"📶 • {category.label} `{_percent_text(percent)}`")
    lines += ["", _STATUS_SEPARATOR, ""]

    members = role.members if role else []
    if members:
        team = ", ".join(member.mention for member in members[:MAX_TEAM_LISTED])
        if len(members) > MAX_TEAM_LISTED:
            team += f" +{len(members) - MAX_TEAM_LISTED} weitere"
    else:
        team = "—"
    lines += ["🧑‍💼 **__TEAM:__**", team, "", _STATUS_SEPARATOR, ""]

    hours = cfg_hours()
    dot = "🟢" if is_support_time(now, hours) else "🔴"
    lines += ["📋 **VOICE-SUPPORT:**", f"🔊 <#{cfg_waiting_room_id()}> {dot}", ""]
    for line in support_hours_lines(hours):
        day, _, times = line.partition(": ")
        lines.append(f"⏱️ **{day}:** {times}")

    embed = discord.Embed(
        title=f"🎫 {guild.name} {STATUS_TITLE_SUFFIX}",
        description="\n".join(lines),
        color=STATUS_COLOR,
    )
    icon = getattr(guild, "icon", None)
    if icon is not None:
        embed.set_thumbnail(url=icon.url)
    if STATUS_BANNER.exists():
        embed.set_image(url=f"attachment://{STATUS_BANNER.name}")
    embed.set_footer(text=f"powered by Wien RP Bot | Zuletzt aktualisiert: {now:%d.%m.%Y %H:%M:%S}")
    return embed


async def update_status(client: discord.Client) -> None:
    """Räumt verwaiste Tickets auf, aktualisiert die Status-Nachricht und den Warteraum-Namen.

    Läufe sind serialisiert, damit Schleife und Konfigurations-Buttons nicht zwei Status-Nachrichten posten."""
    async with _status_lock:
        await _update_status_locked(client)


async def _update_status_locked(client: discord.Client) -> None:
    guild = client.get_guild(GUILD_ID)
    if guild is None:
        return

    _prune_stale(guild)  # Einträge ohne existierenden Kanal (von Hand gelöscht)
    await refresh_panel(guild)

    status_id = cfg_status_channel_id()
    channel = guild.get_channel(status_id)
    if channel is None:
        print(f"[status] Kanal {status_id} nicht gefunden.", flush=True)
    else:
        try:
            embed = status_embed(guild)
            existing = None
            async for message in channel.history(limit=50):
                if (
                    message.author.id == client.user.id
                    and message.embeds
                    and is_status_embed(message.embeds[0])
                ):
                    existing = message
                    break
            if existing is not None:
                await existing.edit(embed=embed)  # Anhänge (Bild unten) bleiben bei einem Edit erhalten
            elif STATUS_BANNER.exists():
                await channel.send(embed=embed, file=discord.File(STATUS_BANNER, filename=STATUS_BANNER.name))
            else:
                await channel.send(embed=embed)
        except discord.Forbidden:
            print(f"[status] Keine Berechtigung in Kanal {status_id}.", flush=True)
        except discord.HTTPException as exc:
            print(f"[status] Status-Nachricht fehlgeschlagen: {exc}", flush=True)

    room_id = cfg_waiting_room_id()
    room = guild.get_channel(room_id)
    if room is None:
        print(f"[status] Warteraum {room_id} nicht gefunden.", flush=True)
        return
    wanted = waiting_room_name(is_support_time(datetime.now(VIENNA), cfg_hours()))
    if room.name != wanted:  # Discord erlaubt nur 2 Umbenennungen pro 10 Minuten
        try:
            await room.edit(name=wanted, reason="Supportzeiten")
        except discord.Forbidden:
            print("[status] Keine Berechtigung, den Warteraum umzubenennen.", flush=True)
        except discord.HTTPException as exc:
            print(f"[status] Warteraum konnte nicht umbenannt werden: {exc}", flush=True)


_client: discord.Client | None = None


@tasks.loop(minutes=STATUS_INTERVAL_MINUTES)
async def _status_loop():
    # Der erste Durchlauf startet sofort. Ein Fehler darf die Schleife nicht beenden.
    try:
        await update_status(_client)
    except Exception as exc:
        print(f"[status] Aktualisierung fehlgeschlagen: {exc!r}", flush=True)


@_status_loop.error
async def _status_loop_error(exc: BaseException):
    print(f"[status] Fehler in der Status-Schleife: {exc!r}", flush=True)


# --- Panel posten und Anbindung --------------------------------------------------------
async def _ensure_ticket_panel(client: discord.Client) -> None:
    panel_id = cfg_panel_channel_id()
    channel = client.get_channel(panel_id)
    if channel is None:
        print(f"[panel] Kanal {panel_id} nicht gefunden.", flush=True)
        return
    try:
        async for message in channel.history(limit=50):
            if (
                message.author.id == client.user.id
                and message.embeds
                and message.embeds[0].title == TICKET_PANEL_TITLE
            ):
                return
        await channel.send(**panel_kwargs())
        print(f"[panel] '{TICKET_PANEL_TITLE}' in #{channel.name} gepostet.", flush=True)
    except discord.Forbidden:
        print(f"[panel] Keine Berechtigung in Kanal {panel_id}.", flush=True)
    except discord.HTTPException as exc:
        print(f"[panel] Panel konnte nicht gepostet werden: {exc}", flush=True)


async def ensure_all_panels(client: discord.Client) -> None:
    """Postet das Ticket-Panel, wenn es im Kanal noch keins gibt, und startet die Status-Schleife."""
    global _client
    _client = client
    await _ensure_ticket_panel(client)
    if not _status_loop.is_running():  # nicht doppelt starten (Reconnect)
        _status_loop.start()


# --- Admin-Konfiguration (/ticket-config) ------------------------------------------------
CONFIG_TITLE = "⚙️ Ticket-Konfiguration"
CONFIG_TIMEOUT = 600  # Sekunden, danach sind die Buttons deaktiviert
MSG_NOT_ADMIN = "❌ Nur Administratoren und der Server-Owner dürfen das."
MSG_NOT_SAVED = "❌ Konnte nicht gespeichert werden."
_ROLE_LABELS = {"general": "Support-Rolle", "lead": "Leitungs-Rolle"}
_CHANNEL_LABELS = {
    "category_id": "Ticket-Kategorie",
    "panel_channel_id": "Panel-Kanal",
    "status_channel_id": "Status-Kanal",
    "feedback_channel_id": "Feedback-Kanal",
    "waiting_room_id": "Warteraum",
}
_CHANNEL_GETTERS = {
    "category_id": cfg_category_id,
    "panel_channel_id": cfg_panel_channel_id,
    "status_channel_id": cfg_status_channel_id,
    "feedback_channel_id": cfg_feedback_channel_id,
    "waiting_room_id": cfg_waiting_room_id,
}
_CHANNEL_HINTS = {
    "panel_channel_id": "Mit „Panel neu posten“ wird das Panel dort gepostet.",
    "status_channel_id": "Mit „Status aktualisieren“ wird die Nachricht dort gepostet.",
    "waiting_room_id": "Mit „Status aktualisieren“ wird der Name dort gesetzt.",
}
NONE_MENTIONS = discord.AllowedMentions.none()


def is_config_admin(interaction: discord.Interaction) -> bool:
    """Administrator oder Server-Owner (die Command-Rechte allein reichen nicht, Server können sie überschreiben)."""
    user, guild = interaction.user, interaction.guild
    perms = getattr(user, "guild_permissions", None)
    if perms is not None and perms.administrator:
        return True
    return guild is not None and user.id == guild.owner_id


def config_embed(guild: discord.Guild) -> discord.Embed:
    embed = discord.Embed(title=CONFIG_TITLE, color=PURPLE)

    role_lines = []
    for key, label in _ROLE_LABELS.items():
        role_id = store.role_id(key)
        if role_id is None:
            value = "nicht gesetzt"
        else:
            role = guild.get_role(role_id)
            if role is None:
                suffix = " ⚠️ nicht gefunden"
            elif team_role_problem(role) is not None:
                suffix = " ⚠️ ungültig"
            else:
                suffix = ""
            value = f"<@&{role_id}>{suffix}"
        role_lines.append(f"{label}: {value}")
    embed.add_field(name="Rollen", value="\n".join(role_lines), inline=False)

    channel_lines = []
    for key, label in _CHANNEL_LABELS.items():
        channel_id = _CHANNEL_GETTERS[key]()
        missing = "" if guild.get_channel(channel_id) else " ⚠️ nicht gefunden"
        channel_lines.append(f"{label}: <#{channel_id}>{missing}")
    embed.add_field(name="Kanäle", value="\n".join(channel_lines), inline=False)

    limit_lines = [f"{category.label}: {cfg_limit(category.key)}" for category in CATEGORIES.values()]
    embed.add_field(name="Limits", value="\n".join(limit_lines), inline=False)
    embed.add_field(name="Support-Zeiten", value="\n".join(support_hours_lines(cfg_hours())), inline=False)
    embed.set_footer(text="Wien RP • Support")
    return embed


async def _refresh_config(config_view: "ConfigView") -> None:
    """Zeigt den neuen Stand in der Konfigurations-Nachricht. Best effort."""
    origin = config_view.origin
    if origin is None or origin.guild is None:
        return
    try:
        await origin.edit_original_response(embed=config_embed(origin.guild))
    except discord.HTTPException as exc:
        print(f"[config] Konfigurations-Nachricht konnte nicht aktualisiert werden: {exc}", flush=True)


async def _update_status_quietly(client: discord.Client) -> None:
    try:
        await update_status(client)
    except Exception as exc:
        print(f"[status] Aktualisierung nach Konfiguration fehlgeschlagen: {exc!r}", flush=True)


async def _save_failed(interaction: discord.Interaction, what: str, exc: OSError) -> None:
    print(f"[config] {what} konnte nicht gespeichert werden: {exc}", flush=True)
    await _say(interaction, MSG_NOT_SAVED)


async def _confirm_edit(interaction: discord.Interaction, text: str) -> None:
    """Bestätigung durch Bearbeiten der Select-Nachricht (Erwähnungen pingen nicht)."""
    try:
        await interaction.response.edit_message(content=text, allowed_mentions=NONE_MENTIONS)
    except discord.HTTPException as exc:
        print(f"[config] Bestätigung fehlgeschlagen: {exc}", flush=True)


async def save_role(interaction: discord.Interaction, view: "_ConfigChildView", key: str, role) -> None:
    problem = team_role_problem(role)
    if problem is not None:
        await _say(interaction, problem, allowed_mentions=NONE_MENTIONS)
        return
    try:
        store.set_roles(key, role.id)
    except OSError as exc:
        await _save_failed(interaction, "Team-Rolle", exc)
        return
    await _confirm_edit(interaction, f"✅ {_ROLE_LABELS[key]} gespeichert: {role.mention}")
    await _update_status_quietly(interaction.client)
    await _refresh_config(view.parent)


async def save_channel(interaction: discord.Interaction, view: "_ConfigChildView", key: str, channel) -> None:
    try:
        store.set_setting(key, channel.id)
    except OSError as exc:
        await _save_failed(interaction, "Kanal-Einstellung", exc)
        return
    text = f"✅ {_CHANNEL_LABELS[key]} gespeichert: <#{channel.id}>"
    if key in _CHANNEL_HINTS:
        text += f"\n{_CHANNEL_HINTS[key]}"
    await _confirm_edit(interaction, text)
    await _refresh_config(view.parent)


def parse_limit(text: str) -> int | None:
    """Ganze Zahl von 1 bis 50 oder None."""
    text = text.strip()
    if not re.fullmatch(r"[0-9]{1,2}", text):
        return None
    value = int(text)
    return value if LIMIT_MIN <= value <= LIMIT_MAX else None


class _ConfigChildView(discord.ui.View):
    """Ephemere Unter-Ansicht der Konfiguration; nur der aufrufende Admin darf sie benutzen."""

    def __init__(self, parent: "ConfigView"):
        super().__init__(timeout=CONFIG_TIMEOUT)
        self.parent = parent
        self.origin: discord.Interaction | None = None  # Interaktion, die diese Nachricht erzeugt hat

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await self.parent.interaction_check(interaction)

    async def on_timeout(self) -> None:
        for item in self.children:
            item.disabled = True
        if self.origin is not None:
            try:
                await self.origin.edit_original_response(view=self)
            except discord.HTTPException:
                pass

    async def on_error(self, interaction: discord.Interaction, error: Exception, item) -> None:
        print(f"[config] Fehler in {type(item).__name__}: {error!r}", flush=True)
        await _say(interaction, "❌ Das hat nicht geklappt.")


class _RoleSetting(discord.ui.RoleSelect):
    def __init__(self, key: str, placeholder: str):
        super().__init__(placeholder=placeholder, min_values=1, max_values=1)
        self.key = key

    async def callback(self, interaction: discord.Interaction):
        await save_role(interaction, self.view, self.key, self.values[0])


class RolesView(_ConfigChildView):
    def __init__(self, parent: "ConfigView"):
        super().__init__(parent)
        self.add_item(_RoleSetting("general", "Support-Rolle wählen …"))
        self.add_item(_RoleSetting("lead", "Leitungs-Rolle wählen …"))


class _ChannelSetting(discord.ui.ChannelSelect):
    def __init__(self, key: str, channel_type: discord.ChannelType, row: int):
        super().__init__(
            placeholder=f"{_CHANNEL_LABELS[key]} wählen …",
            channel_types=[channel_type],
            min_values=1,
            max_values=1,
            row=row,
        )
        self.key = key

    async def callback(self, interaction: discord.Interaction):
        await save_channel(interaction, self.view, self.key, self.values[0])


class ChannelsView(_ConfigChildView):
    def __init__(self, parent: "ConfigView"):
        super().__init__(parent)
        kinds = (
            ("category_id", discord.ChannelType.category),
            ("panel_channel_id", discord.ChannelType.text),
            ("status_channel_id", discord.ChannelType.text),
            ("feedback_channel_id", discord.ChannelType.text),
            ("waiting_room_id", discord.ChannelType.voice),
        )
        for row, (key, kind) in enumerate(kinds):
            self.add_item(_ChannelSetting(key, kind, row))


class _ConfigModal(discord.ui.Modal):
    def __init__(self, parent: "ConfigView", title: str):
        super().__init__(title=title, timeout=CONFIG_TIMEOUT)
        self.parent = parent

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        print(f"[config] Fehler im Formular {type(self).__name__}: {error!r}", flush=True)
        await _say(interaction, "❌ Das hat nicht geklappt.")


class LimitsModal(_ConfigModal):
    def __init__(self, parent: "ConfigView"):
        super().__init__(parent, "Ticket-Limits")
        self.inputs: dict[str, discord.ui.TextInput] = {}
        for category in CATEGORIES.values():
            field = discord.ui.TextInput(
                label=f"{category.label} ({LIMIT_MIN}–{LIMIT_MAX})",
                default=str(cfg_limit(category.key)),
                min_length=1,
                max_length=2,
                required=True,
            )
            self.inputs[category.key] = field
            self.add_item(field)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        limits = {key: parse_limit(field.value) for key, field in self.inputs.items()}
        if any(value is None for value in limits.values()):
            await _say(interaction, f"❌ Limits müssen ganze Zahlen von {LIMIT_MIN} bis {LIMIT_MAX} sein.")
            return
        try:
            store.set_settings({f"limit_{key}": value for key, value in limits.items()})
        except OSError as exc:
            await _save_failed(interaction, "Limits", exc)
            return
        try:
            await interaction.response.defer(ephemeral=True)
        except discord.HTTPException as exc:
            print(f"[config] Defer fehlgeschlagen: {exc}", flush=True)
        await _update_status_quietly(interaction.client)  # aktualisiert Panel und Status
        summary = ", ".join(f"{CATEGORIES[key].label} {value}" for key, value in limits.items())
        await _say(interaction, f"✅ Limits gespeichert: {summary}")
        await _refresh_config(self.parent)


class HoursModal(_ConfigModal):
    def __init__(self, parent: "ConfigView"):
        super().__init__(parent, "Support-Zeiten")
        self.hours = discord.ui.TextInput(
            label="Montag bis Sonntag, eine Zeile pro Tag",
            style=discord.TextStyle.paragraph,
            default=hours_to_text(cfg_hours() or DEFAULT_HOURS),
            placeholder="Montag: 16:00-20:00 (00:00 als Ende = Mitternacht, - = geschlossen)",
            min_length=1,
            max_length=400,
            required=True,
        )
        self.add_item(self.hours)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            hours = parse_hours(self.hours.value)
        except ValueError as exc:
            # Eingabe zum Zurückkopieren mitschicken (das Formular schließt sich beim Absenden).
            submitted = self.hours.value[:400].replace("```", "``\u200b`")
            await _say(interaction, f"❌ {exc}\n```\n{submitted}\n```", allowed_mentions=NONE_MENTIONS)
            return
        try:
            store.set_setting("hours", hours)
        except OSError as exc:
            await _save_failed(interaction, "Support-Zeiten", exc)
            return
        try:
            await interaction.response.defer(ephemeral=True)
        except discord.HTTPException as exc:
            print(f"[config] Defer fehlgeschlagen: {exc}", flush=True)
        await _update_status_quietly(interaction.client)
        await _say(interaction, "✅ Support-Zeiten gespeichert:\n" + "\n".join(support_hours_lines(hours)))
        await _refresh_config(self.parent)


class ConfigView(discord.ui.View):
    """Hauptansicht von /ticket-config. Nicht persistent; nur der aufrufende Admin darf sie bedienen."""

    def __init__(self, owner_id: int):
        super().__init__(timeout=CONFIG_TIMEOUT)
        self.owner_id = owner_id
        self.origin: discord.Interaction | None = None  # die /ticket-config-Interaktion, zum Aktualisieren

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id or not is_config_admin(interaction):
            await _say(interaction, MSG_NOT_ADMIN)
            return False
        return True

    async def on_timeout(self) -> None:
        for item in self.children:
            item.disabled = True
        if self.origin is not None:
            try:
                await self.origin.edit_original_response(view=self)
            except discord.HTTPException:
                pass

    async def on_error(self, interaction: discord.Interaction, error: Exception, item) -> None:
        print(f"[config] Fehler in {type(item).__name__}: {error!r}", flush=True)
        await _say(interaction, "❌ Das hat nicht geklappt.")

    async def _open(self, interaction: discord.Interaction, text: str, view: discord.ui.View) -> None:
        try:
            await interaction.response.send_message(text, view=view, ephemeral=True)
        except discord.HTTPException as exc:
            print(f"[config] Ansicht konnte nicht geöffnet werden: {exc}", flush=True)
            return
        view.origin = interaction

    @discord.ui.button(label="Rollen", style=discord.ButtonStyle.primary, row=0)
    async def roles(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._open(interaction, "Wähle die Team-Rollen. Jede Auswahl wird sofort gespeichert.", RolesView(self))

    @discord.ui.button(label="Kanäle", style=discord.ButtonStyle.primary, row=0)
    async def channels(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._open(interaction, "Wähle die Kanäle. Jede Auswahl wird sofort gespeichert.", ChannelsView(self))

    @discord.ui.button(label="Limits", style=discord.ButtonStyle.primary, row=0)
    async def limits(self, interaction: discord.Interaction, button: discord.ui.Button):
        try:
            await interaction.response.send_modal(LimitsModal(self))
        except discord.HTTPException as exc:
            print(f"[config] Formular konnte nicht geöffnet werden: {exc}", flush=True)

    @discord.ui.button(label="Support-Zeiten", style=discord.ButtonStyle.primary, row=0)
    async def hours(self, interaction: discord.Interaction, button: discord.ui.Button):
        try:
            await interaction.response.send_modal(HoursModal(self))
        except discord.HTTPException as exc:
            print(f"[config] Formular konnte nicht geöffnet werden: {exc}", flush=True)

    @discord.ui.button(label="Panel neu posten", style=discord.ButtonStyle.secondary, row=1)
    async def repost_panel(self, interaction: discord.Interaction, button: discord.ui.Button):
        try:
            await interaction.response.defer(ephemeral=True)
        except discord.HTTPException as exc:
            print(f"[config] Defer fehlgeschlagen: {exc}", flush=True)
            return
        channel = interaction.guild.get_channel(cfg_panel_channel_id()) if interaction.guild else None
        if not isinstance(channel, discord.TextChannel):
            await _say(interaction, "❌ Der Panel-Kanal wurde nicht gefunden. Wähle ihn unter „Kanäle“ aus.")
            return
        try:
            await channel.send(**panel_kwargs())
        except discord.Forbidden:
            print(f"[config] Keine Berechtigung, das Panel in Kanal {channel.id} zu posten.", flush=True)
            await _say(interaction, f"❌ Ich darf in {channel.mention} keine Nachrichten senden.")
            return
        except discord.HTTPException as exc:
            print(f"[config] Panel konnte nicht gepostet werden: {exc}", flush=True)
            await _say(interaction, "❌ Das Panel konnte nicht gepostet werden.")
            return
        await _say(
            interaction,
            f"✅ Panel gepostet in {channel.mention}. Alte Panels bleiben bestehen und lassen sich von Hand löschen.",
        )

    @discord.ui.button(label="Status aktualisieren", style=discord.ButtonStyle.secondary, row=1)
    async def refresh_status(self, interaction: discord.Interaction, button: discord.ui.Button):
        try:
            await interaction.response.defer(ephemeral=True)
        except discord.HTTPException as exc:
            print(f"[config] Defer fehlgeschlagen: {exc}", flush=True)
            return
        try:
            await update_status(interaction.client)
        except Exception as exc:
            print(f"[status] Aktualisierung über /ticket-config fehlgeschlagen: {exc!r}", flush=True)
            await _say(interaction, "❌ Der Status konnte nicht aktualisiert werden.")
            return
        await _say(interaction, "✅ Status aktualisiert.")


async def open_config(interaction: discord.Interaction) -> None:
    """Handler von /ticket-config: Berechtigung prüfen, dann Stand und Buttons anzeigen."""
    if interaction.guild is None or not is_config_admin(interaction):
        await interaction.response.send_message(MSG_NOT_ADMIN, ephemeral=True)
        return
    view = ConfigView(interaction.user.id)
    try:
        await interaction.response.send_message(embed=config_embed(interaction.guild), view=view, ephemeral=True)
    except discord.HTTPException as exc:
        print(f"[config] Konfiguration konnte nicht angezeigt werden: {exc}", flush=True)
        return
    view.origin = interaction


def register(client: discord.Client, tree: app_commands.CommandTree) -> None:
    """Lädt den Speicher, hängt die persistente View und die Admin-Commands an."""
    store.load()

    @tree.command(name="ticket-panel", description="Postet das Ticket-Panel in diesen Kanal.")
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def ticket_panel(interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        try:
            await interaction.channel.send(**panel_kwargs())
        except (discord.Forbidden, discord.HTTPException) as exc:
            print(f"[tickets] Panel konnte nicht gepostet werden: {exc}", flush=True)
            await _reply(interaction, "❌ Ich darf hier keine Nachricht senden.")
            return
        await _reply(interaction, "✅ Panel gepostet.")

    @tree.command(name="ticket-setup", description="Legt die Team-Rollen für das Ticket-System fest.")
    @app_commands.describe(
        support_rolle="Rolle des allgemeinen Supports",
        leitung_rolle="Rolle der Leitungsebene",
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def ticket_setup(
        interaction: discord.Interaction, support_rolle: discord.Role, leitung_rolle: discord.Role
    ):
        for role in (support_rolle, leitung_rolle):
            problem = team_role_problem(role)
            if problem is not None:
                await interaction.response.send_message(
                    problem, ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
                )
                return
        try:
            store.set_roles_many({"general": support_rolle.id, "lead": leitung_rolle.id})
        except OSError as exc:
            print(f"[tickets] Team-Rollen konnten nicht gespeichert werden: {exc}", flush=True)
            await interaction.response.send_message("❌ Konnte nicht gespeichert werden.", ephemeral=True)
            return
        await interaction.response.send_message(
            f"✅ Team-Rollen gespeichert: Support {support_rolle.mention}, "
            f"Leitungsebene {leitung_rolle.mention}",
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        try:
            await update_status(interaction.client)  # Support-Infos sofort aktualisieren
        except Exception as exc:
            print(f"[status] Aktualisierung nach /ticket-setup fehlgeschlagen: {exc!r}", flush=True)

    @tree.command(
        name="ticket-config",
        description="Konfiguriert das Ticket-System: Rollen, Kanäle, Limits und Support-Zeiten.",
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def ticket_config(interaction: discord.Interaction):
        await open_config(interaction)

    client.add_view(TicketPanelView())
    client.add_view(TicketView())
    client.add_view(CloseRequestView())
