"""Verifizierung per Captcha und selbst wählbare Ping-Rollen (Buttons)."""
import asyncio
import io
import os
import time
from dataclasses import dataclass

import discord
from discord import app_commands

import captcha
import logdb

PURPLE = 0x8B3DFF


async def _log(event: str, interaction: discord.Interaction, details: str = "") -> None:
    guild = getattr(interaction, "guild", None)
    await logdb.alog(event, interaction.user, getattr(guild, "id", None), details)

# --- Rollen (IDs aus dem Server ausgelesen) ----------------------------------
VERIFY_ROLE_ID = 1513926559302684828   # "Verify✅️"
CITIZEN_ROLE_ID = 1513926559302684829  # "Wien Rp Bürger"
EXEC_RP_START_ROLE_ID = 1541412814802133092  # "Exec RP Start"
GRANT_ON_VERIFY = (VERIFY_ROLE_ID, CITIZEN_ROLE_ID, EXEC_RP_START_ROLE_ID)

# --- Kanäle ------------------------------------------------------------------
VERIFY_CHANNEL_ID = int(os.environ.get("VERIFY_CHANNEL_ID", "1513926561081069642"))  # Zoll
SELF_ROLES_CHANNEL_ID = int(os.environ.get("SELF_ROLES_CHANNEL_ID", "1513926561349369940"))  # Self-Roles

CAPTCHA_TTL = 180   # Sekunden, wie lange ein Captcha gültig ist
MAX_ATTEMPTS = 3    # Fehlversuche pro Captcha


@dataclass(frozen=True)
class PingRole:
    key: str
    label: str
    emoji: str
    role_id: int
    text: str


PING_ROLES = (
    PingRole("announce", "Ankündigungen", "📢", 1513926559290097845,
             "Wichtige Neuigkeiten und Ankündigungen"),
    PingRole("vote", "Abstimmungen", "📊", 1513926559290097844,
             "Wenn es etwas abzustimmen gibt"),
    PingRole("sneak", "Sneak Peeks", "👀", 1513926559252218076,
             "Erste Einblicke in kommende Updates"),
    PingRole("apply", "Bewerbungen", "🎟️", 1513926559252218071,
             "Wenn Bewerbungen offen sind"),
    PingRole("rpstart", "RP Start", "🚓", 1541412814802133092,
             "Wenn der RP-Start beginnt"),
)

VERIFY_PANEL_TITLE = "🛂 Zollkontrolle – Verifizierung"
PING_PANEL_TITLE = "🔔 Ping-Rollen"


# --- Captcha-Ablauf ------------------------------------------------------------
_pending: dict = {}  # user_id -> {"code", "expires", "attempts"}


async def _new_captcha(user_id: int) -> bytes:
    code = captcha.random_code()
    _pending[user_id] = {
        "code": code,
        "expires": time.monotonic() + CAPTCHA_TTL,
        "attempts": MAX_ATTEMPTS,
    }
    return await asyncio.to_thread(captcha.generate, code)


def _captcha_file(png: bytes) -> discord.File:
    return discord.File(io.BytesIO(png), filename="captcha.png")


def captcha_embed() -> discord.Embed:
    embed = discord.Embed(
        title="🔐 Captcha",
        description=(
            "Lies den Code im Bild ab und klicke dann auf **Code eingeben**.\n"
            "Groß- und Kleinschreibung ist egal.\n\n"
            f"⏱️ **{CAPTCHA_TTL // 60} Minuten** Zeit · 🎯 **{MAX_ATTEMPTS} Versuche**"
        ),
        color=PURPLE,
    )
    embed.set_image(url="attachment://captcha.png")
    return embed


async def _grant_roles(interaction: discord.Interaction):
    member = interaction.user
    roles = [interaction.guild.get_role(rid) for rid in GRANT_ON_VERIFY]
    missing = [rid for rid, r in zip(GRANT_ON_VERIFY, roles) if r is None]
    roles = [r for r in roles if r is not None]
    if missing:
        print(f"[verify] Rollen nicht gefunden: {missing}", flush=True)
    if not roles:
        await _log("verify_error", interaction, "keine Rollen gefunden")
        await interaction.response.send_message(
            "❌ Die Verify-Rollen existieren nicht mehr. Bitte melde das dem Team.", ephemeral=True
        )
        return
    try:
        await member.add_roles(*roles, reason="Captcha gelöst")
    except discord.Forbidden:
        print("[verify] Keine Berechtigung, Rollen zu vergeben (Rollen-Hierarchie prüfen).", flush=True)
        await _log("verify_error", interaction, "Forbidden beim Rollen vergeben")
        await interaction.response.send_message(
            "❌ Ich darf dir die Rollen gerade nicht geben. Bitte melde das dem Team.", ephemeral=True
        )
        return
    await _log("verify_success", interaction, "Rollen: " + ",".join(str(r.id) for r in roles))
    embed = discord.Embed(
        title="✅ Erfolgreich verifiziert!",
        description=(
            "Willkommen in Wien! 🇦🇹\n"
            f"Du hast jetzt Zugriff auf den Server: {', '.join(r.mention for r in roles)}"
        ),
        color=0x57F287,
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


class CodeModal(discord.ui.Modal, title="Captcha lösen"):
    code = discord.ui.TextInput(
        label="Code aus dem Bild",
        placeholder="z. B. K7QM2",
        min_length=3,
        max_length=10,
    )

    async def on_submit(self, interaction: discord.Interaction):
        entry = _pending.get(interaction.user.id)
        if entry is None or time.monotonic() > entry["expires"]:
            _pending.pop(interaction.user.id, None)
            await _log("verify_expired", interaction)
            await interaction.response.send_message(
                "⏱️ Das Captcha ist abgelaufen. Klicke im Zoll-Kanal erneut auf **Jetzt verifizieren**.",
                ephemeral=True,
            )
            return
        given = self.code.value.strip().replace(" ", "").upper()
        if given == entry["code"]:
            _pending.pop(interaction.user.id, None)
            await _grant_roles(interaction)
            return
        entry["attempts"] -= 1
        if entry["attempts"] <= 0:
            _pending.pop(interaction.user.id, None)
            await _log("verify_locked", interaction, f"{MAX_ATTEMPTS} Fehlversuche")
            await interaction.response.send_message(
                "❌ Falscher Code, keine Versuche mehr. Klicke erneut auf **Jetzt verifizieren** "
                "für ein neues Captcha.",
                ephemeral=True,
            )
        else:
            await _log("verify_fail", interaction, f"noch {entry['attempts']} Versuch(e)")
            await interaction.response.send_message(
                f"❌ Falscher Code. Noch **{entry['attempts']}** Versuch(e). "
                "Du kannst auch oben ein neues Captcha anfordern.",
                ephemeral=True,
            )


class CaptchaView(discord.ui.View):
    def __init__(self, owner_id: int):
        super().__init__(timeout=CAPTCHA_TTL + 30)
        self.owner_id = owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.owner_id

    @discord.ui.button(label="Code eingeben", emoji="⌨️", style=discord.ButtonStyle.primary)
    async def enter(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(CodeModal())

    @discord.ui.button(label="Neues Captcha", emoji="🔄", style=discord.ButtonStyle.secondary)
    async def refresh(self, interaction: discord.Interaction, button: discord.ui.Button):
        png = await _new_captcha(interaction.user.id)
        await _log("captcha_refresh", interaction)
        await interaction.response.edit_message(
            embed=captcha_embed(), attachments=[_captcha_file(png)], view=self
        )


# --- Panels --------------------------------------------------------------------
class VerifyPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Jetzt verifizieren",
        emoji="✅",
        style=discord.ButtonStyle.success,
        custom_id="wienrp:verify:start",
    )
    async def start(self, interaction: discord.Interaction, button: discord.ui.Button):
        member = interaction.user
        if member.get_role(VERIFY_ROLE_ID) is not None:
            await interaction.response.send_message("✅ Du bist bereits verifiziert.", ephemeral=True)
            return
        png = await _new_captcha(member.id)
        await _log("verify_start", interaction)
        await interaction.response.send_message(
            embed=captcha_embed(),
            file=_captcha_file(png),
            view=CaptchaView(member.id),
            ephemeral=True,
        )


def verify_panel_embed() -> discord.Embed:
    embed = discord.Embed(
        title=VERIFY_PANEL_TITLE,
        description=(
            "Willkommen am Flughafen von **Wien RP**! 🇦🇹\n"
            "Bevor du einreisen darfst, musst du kurz beweisen, dass du kein Roboter bist.\n\n"
            "**So geht's:**\n"
            "1️⃣ Klicke auf **Jetzt verifizieren**\n"
            "2️⃣ Lies den Code im Captcha-Bild ab\n"
            "3️⃣ Gib ihn ein und erhalte Zugriff auf den Server"
        ),
        color=PURPLE,
    )
    embed.set_footer(text="Wien RP • Zollkontrolle")
    return embed


class PingRolesView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        for pr in PING_ROLES:
            button = discord.ui.Button(
                label=pr.label,
                emoji=pr.emoji,
                style=discord.ButtonStyle.secondary,
                custom_id=f"wienrp:ping:{pr.key}",
            )
            button.callback = self._make_callback(pr)
            self.add_item(button)

    @staticmethod
    def _make_callback(pr: PingRole):
        async def callback(interaction: discord.Interaction):
            role = interaction.guild.get_role(pr.role_id)
            if role is None:
                await interaction.response.send_message(
                    "❌ Diese Rolle gibt es nicht mehr. Bitte melde das dem Team.", ephemeral=True
                )
                return
            member = interaction.user
            try:
                if member.get_role(pr.role_id) is not None:
                    await member.remove_roles(role, reason="Ping-Rolle abgewählt")
                    msg = f"🔕 Du erhältst keine **{pr.label}**-Pings mehr."
                    await _log("ping_off", interaction, pr.key)
                else:
                    await member.add_roles(role, reason="Ping-Rolle gewählt")
                    msg = f"🔔 Du erhältst jetzt **{pr.label}**-Pings."
                    await _log("ping_on", interaction, pr.key)
            except discord.Forbidden:
                print(f"[pings] Keine Berechtigung für Rolle {pr.role_id}.", flush=True)
                await _log("ping_error", interaction, pr.key)
                msg = "❌ Ich darf diese Rolle gerade nicht vergeben. Bitte melde das dem Team."
            await interaction.response.send_message(msg, ephemeral=True)

        return callback


def ping_panel_embed() -> discord.Embed:
    lines = [f"{pr.emoji} **{pr.label}**: {pr.text}" for pr in PING_ROLES]
    embed = discord.Embed(
        title=PING_PANEL_TITLE,
        description=(
            "Wähle, worüber du benachrichtigt werden möchtest.\n"
            "Klicke einen Button zum **Aktivieren**, erneut klicken zum **Deaktivieren**.\n\n"
            + "\n".join(lines)
        ),
        color=PURPLE,
    )
    embed.set_footer(text="Wien RP • Self-Roles")
    return embed


async def ensure_panel(client: discord.Client, channel_id: int, title: str, embed_fn, view_fn) -> None:
    """Postet ein Panel, wenn es im Kanal noch keins gibt (kein Doppelpost bei Neustart)."""
    channel = client.get_channel(channel_id)
    if channel is None:
        print(f"[panel] Kanal {channel_id} nicht gefunden.", flush=True)
        return
    try:
        async for message in channel.history(limit=50):
            if (
                message.author.id == client.user.id
                and message.embeds
                and message.embeds[0].title == title
            ):
                return
        await channel.send(embed=embed_fn(), view=view_fn())
        print(f"[panel] '{title}' in #{channel.name} gepostet.", flush=True)
    except discord.Forbidden:
        print(f"[panel] Keine Berechtigung in Kanal {channel_id}.", flush=True)


async def ensure_all_panels(client: discord.Client) -> None:
    await ensure_panel(client, VERIFY_CHANNEL_ID, VERIFY_PANEL_TITLE, verify_panel_embed, VerifyPanelView)
    await ensure_panel(client, SELF_ROLES_CHANNEL_ID, PING_PANEL_TITLE, ping_panel_embed, PingRolesView)


def register(client: discord.Client, tree: app_commands.CommandTree) -> None:
    """Hängt Views (persistent) und Admin-Commands an."""

    @tree.command(name="verify-panel", description="Postet das Verifizierungs-Panel in diesen Kanal.")
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def verify_panel(interaction: discord.Interaction):
        await interaction.channel.send(embed=verify_panel_embed(), view=VerifyPanelView())
        await interaction.response.send_message("✅ Panel gepostet.", ephemeral=True)

    @tree.command(name="ping-panel", description="Postet das Ping-Rollen-Panel in diesen Kanal.")
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def ping_panel(interaction: discord.Interaction):
        await interaction.channel.send(embed=ping_panel_embed(), view=PingRolesView())
        await interaction.response.send_message("✅ Panel gepostet.", ephemeral=True)

    @tree.command(name="captcha-test", description="Zeigt ein Beispiel-Captcha (nur Vorschau, vergibt keine Rolle).")
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def captcha_test(interaction: discord.Interaction):
        png = await asyncio.to_thread(captcha.generate, captcha.random_code())
        await interaction.response.send_message(
            embed=captcha_embed(), file=_captcha_file(png), ephemeral=True
        )

    client.add_view(VerifyPanelView())
    client.add_view(PingRolesView())
