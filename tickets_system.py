"""Ticket-System: Panel mit Kategorie-Dropdown und Ticket-Kanäle pro Mitglied."""
import asyncio
import os
from datetime import datetime, timezone
from pathlib import Path

import discord
from discord import app_commands

from tickets_core import (
    CATEGORIES,
    TicketStore,
    channel_name_for,
    format_duration,
    load_percent,
    new_case_id,
)

PURPLE = 0x8B3DFF

# --- IDs (aus dem Server ausgelesen, per Umgebungsvariable überschreibbar) ---------
GUILD_ID = int(os.environ.get("TICKET_GUILD_ID", "1513926559252218069"))
TICKET_CATEGORY_ID = int(os.environ.get("TICKET_CATEGORY_ID", "1513926562318123130"))  # Kategorie "Support"
TICKET_PANEL_CHANNEL_ID = int(os.environ.get("TICKET_PANEL_CHANNEL_ID", "1513926562318123131"))
STATUS_CHANNEL_ID = int(os.environ.get("TICKET_STATUS_CHANNEL_ID", "1517600744277278822"))
FEEDBACK_CHANNEL_ID = int(os.environ.get("TICKET_FEEDBACK_CHANNEL_ID", "1518989075070193934"))
WAITING_ROOM_CHANNEL_ID = int(os.environ.get("TICKET_WAITING_ROOM_ID", "1513926562318123132"))

TICKET_PANEL_TITLE = "🎫 SUPPORT"
BANNER = Path(__file__).parent / "assets" / "support.png"

store = TicketStore(Path(__file__).parent / "data" / "tickets.json")

# Prüfung, Kanalerstellung und Speichern müssen zusammen passieren, sonst entstehen
# bei zwei schnellen Klicks zwei Tickets.
_create_lock = asyncio.Lock()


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
        percent = load_percent(used, category.limit)
        lines.append(f"{category.label}: Verfügbar {used}/{category.limit} ({percent}%)")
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
            # Auswahl zurücksetzen, damit wieder der Platzhalter angezeigt wird.
            if interaction.message is not None:
                try:
                    await interaction.message.edit(view=TicketPanelView())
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
    if role is None:
        await _reply(interaction, "❌ Das Team ist noch nicht eingerichtet. Bitte melde das dem Team.")
        return
    parent = guild.get_channel(TICKET_CATEGORY_ID)
    if not isinstance(parent, discord.CategoryChannel):
        print(f"[tickets] Support-Kategorie {TICKET_CATEGORY_ID} nicht gefunden.", flush=True)
        await _reply(interaction, "❌ Die Support-Kategorie wurde nicht gefunden. Bitte melde das dem Team.")
        return

    user = interaction.user
    channel = None
    ticket = None
    async with _create_lock:
        # Einträge ohne existierenden Kanal (von Hand gelöscht) aufräumen.
        for stale in [t for t in store.open_tickets() if guild.get_channel(t["channel_id"]) is None]:
            try:
                store.remove(stale["channel_id"])
            except OSError as exc:
                print(f"[tickets] Aufräumen fehlgeschlagen: {exc}", flush=True)

        open_in_category = store.open_tickets(category_key)
        own = next((t for t in open_in_category if t["user_id"] == user.id), None)
        if own is not None:
            await _reply(interaction, f"Du hast bereits ein offenes Ticket: <#{own['channel_id']}>")
            return
        if len(open_in_category) >= category.limit:
            await _reply(
                interaction,
                f"❌ Für diese Kategorie sind gerade keine Tickets verfügbar "
                f"({len(open_in_category)}/{category.limit}).",
            )
            return

        view_perms = dict(
            view_channel=True, send_messages=True, read_message_history=True, attach_files=True
        )
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            user: discord.PermissionOverwrite(**view_perms),
            role: discord.PermissionOverwrite(**view_perms),
            guild.me: discord.PermissionOverwrite(
                **view_perms, manage_channels=True, embed_links=True
            ),
        }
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
        )
    except (discord.Forbidden, discord.HTTPException) as exc:
        print(f"[tickets] Ticket-Nachricht fehlgeschlagen in {channel.id}: {exc}", flush=True)
    await _reply(interaction, f"✅ Dein Ticket wurde erstellt: {channel.mention}")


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
    return role_id is not None and any(role.id == role_id for role in member.roles)


async def _say(interaction: discord.Interaction, text: str) -> None:
    """Ephemere Antwort, egal ob die Interaktion schon beantwortet wurde."""
    try:
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await interaction.response.send_message(text, ephemeral=True)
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
        feedback = channel.guild.get_channel(FEEDBACK_CHANNEL_ID)
        if feedback is None:
            print(f"[tickets] Feedback-Kanal {FEEDBACK_CHANNEL_ID} nicht gefunden.", flush=True)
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

    @discord.ui.button(
        label="Schließen", emoji="❌", style=discord.ButtonStyle.danger, custom_id="wienrp:ticket:close"
    )
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket = store.get_by_channel(interaction.channel_id)
        if ticket is None:
            await _say(interaction, MSG_GONE)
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
        await interaction.response.edit_message(embed=ticket_embed(ticket, interaction.guild), view=self)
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
        text = f"🔔 {interaction.user.mention} möchte das Ticket schließen."
        mentions = discord.AllowedMentions.none()
        if role is not None:
            text = f"{role.mention} {text}"
            mentions = discord.AllowedMentions(roles=[role])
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
        await interaction.response.edit_message(
            content=f"❌ Die Schließungs-Anfrage wurde von {interaction.user.mention} abgelehnt.",
            view=None,
            allowed_mentions=discord.AllowedMentions.none(),
        )


# --- Panel posten und Anbindung --------------------------------------------------------
async def ensure_all_panels(client: discord.Client) -> None:
    """Postet das Ticket-Panel, wenn es im Kanal noch keins gibt (kein Doppelpost bei Neustart)."""
    channel = client.get_channel(TICKET_PANEL_CHANNEL_ID)
    if channel is None:
        print(f"[panel] Kanal {TICKET_PANEL_CHANNEL_ID} nicht gefunden.", flush=True)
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
        print(f"[panel] Keine Berechtigung in Kanal {TICKET_PANEL_CHANNEL_ID}.", flush=True)


def register(client: discord.Client, tree: app_commands.CommandTree) -> None:
    """Lädt den Speicher, hängt die persistente View und die Admin-Commands an."""
    store.load()

    @tree.command(name="ticket-panel", description="Postet das Ticket-Panel in diesen Kanal.")
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def ticket_panel(interaction: discord.Interaction):
        await interaction.channel.send(**panel_kwargs())
        await interaction.response.send_message("✅ Panel gepostet.", ephemeral=True)

    client.add_view(TicketPanelView())
    client.add_view(TicketView())
    client.add_view(CloseRequestView())
