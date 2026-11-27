import os
import sys
from pathlib import Path

import discord
from discord import app_commands

BANNER_PATH = Path(__file__).parent / "assets" / "willkommen.png"
BANNER_NAME = "willkommen.png"

TOKEN = os.environ.get("TOKEN") or os.environ.get("DISCORD_TOKEN")

# Die Willkommensnachricht geht in den Kanal, dessen Name "einreisen" enthält
# (Emojis und Trennzeichen im Namen stören nicht, z. B. "🛂｜einreisen").
WELCOME_CHANNEL_NAME = "einreisen"

# Feste ID des Einreisen-Kanals, hat Vorrang vor der Namenssuche. Lässt sich per
# Umgebungsvariable WELCOME_CHANNEL_ID überschreiben.
# Ohne Treffer wird zuletzt der System-Kanal des Servers genutzt.
WELCOME_CHANNEL_ID = os.environ.get("WELCOME_CHANNEL_ID", "1513926561081069639")

ROT_WEISS_ROT = 0xED2939

# Nach wie vielen Sekunden die Ping-Nachricht gelöscht wird.
PING_DELETE_AFTER = 5

intents = discord.Intents.default()
intents.members = True  # Für on_member_join. Im Developer Portal "Server Members Intent" aktivieren!

client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)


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
    embed.set_image(url=f"attachment://{BANNER_NAME}")
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.set_footer(text=f"Viel Spaß auf Wien RP! 🇦🇹 • Du bist Mitglied Nr. {guild.member_count}")
    return embed


def banner_file() -> discord.File:
    # Pro Nachricht ein neues File-Objekt, ein File kann nur einmal gesendet werden.
    return discord.File(BANNER_PATH, filename=BANNER_NAME)


def get_welcome_channel(guild: discord.Guild):
    if WELCOME_CHANNEL_ID and WELCOME_CHANNEL_ID.isdigit():
        channel = guild.get_channel(int(WELCOME_CHANNEL_ID))
        if channel is not None:
            return channel
    for channel in guild.text_channels:
        if WELCOME_CHANNEL_NAME in channel.name.lower():
            return channel
    return guild.system_channel


@client.event
async def setup_hook():
    await tree.sync()


@client.event
async def on_ready():
    print(f"Eingeloggt als {client.user} (ID: {client.user.id})", flush=True)


@client.event
async def on_member_join(member: discord.Member):
    channel = get_welcome_channel(member.guild)
    if channel is None:
        return
    try:
        # Ping als eigene Nachricht, die sich nach kurzer Zeit selbst löscht.
        await channel.send(member.mention, delete_after=PING_DELETE_AFTER)
        await channel.send(
            embed=build_welcome_embed(member, member.guild),
            file=banner_file(),
        )
    except discord.Forbidden:
        print(f"Keine Berechtigung, im Kanal {channel} zu schreiben.", flush=True)


@tree.command(name="willkommen", description="Zeigt die Willkommensnachricht als Vorschau.")
@app_commands.default_permissions(administrator=True)
@app_commands.guild_only()
async def willkommen(interaction: discord.Interaction):
    await interaction.response.send_message(
        embed=build_welcome_embed(interaction.user, interaction.guild),
        file=banner_file(),
    )


if __name__ == "__main__":
    if not TOKEN:
        sys.exit("TOKEN ist nicht gesetzt. Bitte als Umgebungsvariable eintragen.")
    client.run(TOKEN)
