import asyncio
import io
import os
import sys
import unicodedata
from pathlib import Path

import discord
from discord import app_commands

import logdb
import roles_system
import tickets_system

ASSETS = Path(__file__).parent / "assets"
WELCOME_BANNER = ASSETS / "willkommen.png"
LEAVE_BANNER = ASSETS / "tschuess.png"  # Optional: ohne Datei kommt der Abschied ohne Banner.

TOKEN = os.environ.get("TOKEN") or os.environ.get("DISCORD_TOKEN")

# --- Kanäle ---------------------------------------------------------------
# Die Willkommensnachricht geht in den Kanal "Eingereist". Namen werden normalisiert,
# Sonderzeichen wie 『🛬』𝐄𝐢𝐧𝐠𝐞𝐫𝐞𝐢𝐬𝐭 werden also zu "eingereist".
WELCOME_CHANNEL_NAME = "eingereis"

# Feste ID des Einreisen-Kanals, hat Vorrang vor der Namenssuche. Lässt sich per
# Umgebungsvariable WELCOME_CHANNEL_ID überschreiben.
# Ohne Treffer wird zuletzt der System-Kanal des Servers genutzt.
WELCOME_CHANNEL_ID = os.environ.get("WELCOME_CHANNEL_ID", "1513926561081069639")

# Die Abschiedsnachricht geht in den Kanal "Ausgereist" (feste ID, Namenssuche als Ersatz).
# Ohne Treffer wird nichts gesendet.
LEAVE_CHANNEL_NAME = "ausgereis"
LEAVE_CHANNEL_ID = os.environ.get("LEAVE_CHANNEL_ID", "1513926561081069640")

ROT_WEISS_ROT = 0xED2939

# Nach wie vielen Sekunden die Ping-Nachricht gelöscht wird.
PING_DELETE_AFTER = 5

intents = discord.Intents.default()
intents.members = True  # Für on_member_join/remove. Im Developer Portal "Server Members Intent" aktivieren!

client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)


# --- Embeds ---------------------------------------------------------------
def build_welcome_embed(member: discord.abc.User, guild: discord.Guild) -> discord.Embed:
    embed = discord.Embed(
        title="🇦🇹 Willkommen auf Wien RP! 🇦🇹",
        description=(
            f"Herzlich willkommen auf **Wien RP**, {member.mention}!\n"
            "Dein neues Zuhause für realistisches und spannendes Roleplay "
            "in der österreichischen Hauptstadt!"
        ),
        color=ROT_WEISS_ROT,
    )
    embed.add_field(
        name="Deine Möglichkeiten",
        value=(
            "🚓 Werde **Polizist** und sorge für Recht und Ordnung.\n"
            "🚑 Rette Leben als **Sanitäter** oder **Arzt**.\n"
            "🚕 Starte deine Karriere als **Taxifahrer**, **Unternehmer** oder **Mechaniker**.\n"
            "💼 Baue dein eigenes Unternehmen auf und schreibe deine persönliche Geschichte."
        ),
        inline=False,
    )
    embed.add_field(
        name="📜 Unsere Regeln",
        value=(
            "• Respektvoller Umgang mit allen Spielern\n"
            "• Realistisches Roleplay steht an erster Stelle\n"
            "• Kein RDM, VDM oder FailRP\n"
            "• Hab Spaß und gestalte deine eigene Story"
        ),
        inline=False,
    )
    embed.add_field(
        name="🎉 Viel Erfolg!",
        value=(
            "Unser Team wünscht dir viel Erfolg und unvergessliche Erlebnisse auf Wien RP!\n"
            "Bei Fragen oder Problemen steht dir unser Support jederzeit zur Verfügung."
        ),
        inline=False,
    )
    embed.set_image(url=f"attachment://{WELCOME_BANNER.name}")
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.set_footer(text=f"Viel Spaß auf Wien RP! 🇦🇹 • Du bist Mitglied Nr. {guild.member_count}")
    return embed


def build_leave_embed(member: discord.abc.User) -> discord.Embed:
    # Kein Ping im Text: Die Person hat den Server schon verlassen.
    embed = discord.Embed(
        title="👋 Auf Wiedersehen und bis bald auf Wien RP! 🇦🇹",
        description=(
            f"Vielen Dank, dass du heute Teil von Wien RP warst, **{member.display_name}**.\n\n"
            "Wir hoffen, du hattest spannende RP-Erlebnisse, interessante Begegnungen "
            "und jede Menge Spaß auf unserem Server. Deine Geschichten und dein Roleplay "
            "machen unsere Community zu etwas Besonderem.\n\n"
            "💙 Wir freuen uns darauf, dich bald wieder in Wien begrüßen zu dürfen.\n\n"
            "Bis zum nächsten Mal und pass auf dich auf!"
        ),
        color=ROT_WEISS_ROT,
    )
    if LEAVE_BANNER.exists():
        embed.set_image(url=f"attachment://{LEAVE_BANNER.name}")
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.set_footer(text="Dein Wien RP Team 🇦🇹")
    return embed


def banner_file(path: Path):
    # Pro Nachricht ein neues File-Objekt, ein File kann nur einmal gesendet werden.
    # Fehlt das Bild, wird einfach ohne Banner gesendet.
    if not path.exists():
        return None
    return discord.File(path, filename=path.name)


# --- Kanäle finden --------------------------------------------------------
def normalize(name: str) -> str:
    """Macht aus 『🛬』𝐄𝐢𝐧𝐠𝐞𝐫𝐞𝐢𝐬𝐭 den Text 'eingereist' (Sonderzeichen und Emojis fallen weg)."""
    text = unicodedata.normalize("NFKC", name).casefold()
    return "".join(ch for ch in text if ch.isalnum())


def find_channel(guild: discord.Guild, channel_id, name_part: str):
    if channel_id and str(channel_id).isdigit():
        channel = guild.get_channel(int(channel_id))
        if channel is not None:
            return channel
    for channel in guild.text_channels:
        if name_part in normalize(channel.name):
            return channel
    return None


def get_welcome_channel(guild: discord.Guild):
    return find_channel(guild, WELCOME_CHANNEL_ID, WELCOME_CHANNEL_NAME) or guild.system_channel


def get_leave_channel(guild: discord.Guild):
    return find_channel(guild, LEAVE_CHANNEL_ID, LEAVE_CHANNEL_NAME)


def embed_kwargs(embed: discord.Embed, banner: Path) -> dict:
    kwargs = {"embed": embed}
    file = banner_file(banner)
    if file is not None:
        kwargs["file"] = file
    return kwargs


# --- Events ---------------------------------------------------------------
_panels_checked = False


@client.event
async def setup_hook():
    logdb.init()
    roles_system.register(client, tree)
    tickets_system.register(client, tree)
    await tree.sync()


@client.event
async def on_ready():
    global _panels_checked
    print(f"Eingeloggt als {client.user} (ID: {client.user.id})", flush=True)
    if not _panels_checked:  # on_ready kann bei Reconnects mehrfach feuern
        _panels_checked = True
        await roles_system.ensure_all_panels(client)
        await tickets_system.ensure_all_panels(client)


@client.event
async def on_member_join(member: discord.Member):
    await logdb.alog("join", member, member.guild.id, f"Mitglied Nr. {member.guild.member_count}")
    channel = get_welcome_channel(member.guild)
    if channel is None:
        return
    try:
        # Ping als eigene Nachricht, die sich nach kurzer Zeit selbst löscht.
        await channel.send(member.mention, delete_after=PING_DELETE_AFTER)
        await channel.send(
            **embed_kwargs(build_welcome_embed(member, member.guild), WELCOME_BANNER)
        )
    except discord.Forbidden:
        print(f"Keine Berechtigung, im Kanal {channel} zu schreiben.", flush=True)


@client.event
async def on_member_remove(member: discord.Member):
    await logdb.alog("leave", member, member.guild.id, f"Mitglieder jetzt: {member.guild.member_count}")
    channel = get_leave_channel(member.guild)
    if channel is None:
        return
    try:
        await channel.send(**embed_kwargs(build_leave_embed(member), LEAVE_BANNER))
    except discord.Forbidden:
        print(f"Keine Berechtigung, im Kanal {channel} zu schreiben.", flush=True)


# --- Vorschau-Commands (nur Admins) ---------------------------------------
@tree.command(name="willkommen", description="Zeigt die Willkommensnachricht als Vorschau.")
@app_commands.default_permissions(administrator=True)
@app_commands.guild_only()
async def willkommen(interaction: discord.Interaction):
    await interaction.response.send_message(
        **embed_kwargs(build_welcome_embed(interaction.user, interaction.guild), WELCOME_BANNER)
    )


@tree.command(name="tschuess", description="Zeigt die Abschiedsnachricht als Vorschau.")
@app_commands.default_permissions(administrator=True)
@app_commands.guild_only()
async def tschuess(interaction: discord.Interaction):
    await interaction.response.send_message(
        **embed_kwargs(build_leave_embed(interaction.user), LEAVE_BANNER)
    )


@tree.command(name="logs", description="Zeigt die letzten Log-Einträge (Verify, Beitritte, Austritte, Pings).")
@app_commands.describe(
    anzahl="Wie viele Einträge (1-50, Standard 15)",
    nutzer="Nur Einträge dieses Nutzers",
    ereignis="Nur dieses Ereignis, z. B. verify_success, verify_fail, join, leave, ping_on",
)
@app_commands.default_permissions(administrator=True)
@app_commands.guild_only()
async def logs(
    interaction: discord.Interaction,
    anzahl: app_commands.Range[int, 1, 50] = 15,
    nutzer: discord.Member | None = None,
    ereignis: str | None = None,
):
    rows = await asyncio.to_thread(logdb.recent, anzahl, nutzer.id if nutzer else None, ereignis)
    if not rows:
        await interaction.response.send_message("Keine passenden Einträge.", ephemeral=True)
        return
    lines = [
        f"{ts[:19].replace('T', ' ')} UTC | {event:<15} | {username or '?'} ({user_id}) | {details}".rstrip(" |")
        for ts, user_id, username, event, details in rows
    ]
    text = "\n".join(lines)
    stats = ", ".join(f"{event}: {n}" for event, n in await asyncio.to_thread(logdb.counts))
    if len(text) <= 1800:
        await interaction.response.send_message(
            f"**Letzte {len(rows)} Einträge** (neueste zuerst)\n```\n{text}\n```\nGesamt: {stats}",
            ephemeral=True,
        )
    else:
        file = discord.File(io.BytesIO(text.encode("utf-8")), filename="logs.txt")
        await interaction.response.send_message(f"Gesamt: {stats}", file=file, ephemeral=True)


if __name__ == "__main__":
    if not TOKEN:
        sys.exit("TOKEN ist nicht gesetzt. Bitte als Umgebungsvariable eintragen.")
    client.run(TOKEN)
