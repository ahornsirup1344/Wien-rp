import os
import sys

import discord

TOKEN = os.environ.get("TOKEN") or os.environ.get("DISCORD_TOKEN")
if not TOKEN:
    sys.exit("TOKEN ist nicht gesetzt. Bitte als Umgebungsvariable eintragen.")

intents = discord.Intents.default()
client = discord.Client(intents=intents)


@client.event
async def on_ready():
    print(f"Eingeloggt als {client.user} (ID: {client.user.id})", flush=True)


client.run(TOKEN)
