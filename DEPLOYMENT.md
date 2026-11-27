# Deployment-Workflow (Wien-rp Discord Bot)

Python Discord Bot, gehostet auf Altare (console.altare.gg), Deploy direkt aus GitHub.

## Branches

| Branch | Zweck | Deployt? |
|--------|-------|----------|
| `main` | Live-Stand. Das läuft auf dem Server. | Ja, automatisch bei jedem Push |
| `dev`  | Hier wird gearbeitet und getestet. | Nein |

**Regel:** Nie direkt auf `main` arbeiten. Alles läuft über `dev`.

## Ablauf

1. Auf `dev` wechseln und arbeiten:
   ```powershell
   git checkout dev
   ```
2. Änderungen committen und pushen (Server bleibt unberührt):
   ```powershell
   git add .
   git commit -m "Beschreibung der Änderung"
   git push origin dev
   ```
3. Wenn alles fertig und getestet ist, `dev` in `main` mergen, das geht live:
   ```powershell
   git checkout main
   git merge dev
   git push origin main
   ```
   (Alternativ auf GitHub einen Pull Request `dev` -> `main` erstellen und mergen.)
4. Zurück zu `dev` wechseln:
   ```powershell
   git checkout dev
   ```

## Notfall: Live-Stand ist kaputt

Letzten guten Commit auf `main` wiederherstellen:

```powershell
git checkout main
git revert HEAD
git push origin main
```

## Altare-Einstellungen

- **Quelle:** GitHub, Repository `Wien-rp`
- **Branch:** `main`
- **Stammverzeichnis:** `./`
- **Laufzeit:** Python 3.13
- **Installationsbefehl:** `pip install -r requirements.txt`
- **Build-Befehl:** leer
- **Startbefehl:** `python main.py`
- **Bei einem Push:** Automatisch deployen
- **Umgebungsvariablen:** `TOKEN` (nur in der Altare-Konsole eintragen)

## Wichtig

- Den Discord-Token **nie** ins Repo committen. Er gehört nur in die Umgebungsvariablen bei Altare.
- Lokal den Token in einer `.env` halten und diese per `.gitignore` ausschließen.
- Der Bot braucht eine `requirements.txt` und die Startdatei `main.py` im Hauptordner, sonst schlägt das Deploy fehl.

## Ticket-System

Erste Inbetriebnahme (und nach jedem Wechsel des Speicherorts):

- **Bot-Rechte:** Kanäle verwalten (auch direkt am Warteraum-Sprachkanal, sonst klappt die Umbenennung nicht), Nachrichten senden, Nachrichtenverlauf lesen, Dateien anhängen, Links einbetten.
- **Members Intent:** Der „Server Members Intent“ (für die Team-Liste) ist ein privilegierter Intent und wird im Developer Portal unter Bot aktiviert, er ist kein Bot-Recht.
- **Team-Rollen:** Die Support- und die Leitungsrolle müssen auf „erwähnbar“ stehen, oder der Bot braucht das Recht, alle Rollen zu erwähnen. Sonst wird das Team im Ticket nicht gepingt.
- **Einrichten:** Einmal `/ticket-config` ausführen (nur Administratoren und Server-Owner): Rollen, Kanäle, Limits und Support-Zeiten lassen sich dort per Auswahl und Formular ändern, `Panel neu posten` und `Status aktualisieren` wenden sie sofort an. Gespeicherte Werte haben Vorrang vor den Umgebungsvariablen. `/ticket-setup` (`support_rolle`, `leitung_rolle`) setzt nur die Team-Rollen und bleibt als Kurzform, `/ticket-panel` postet das Panel in den aktuellen Kanal. Ohne gesetzte Rollen können keine Tickets erstellt werden.
- **Hinweise zu /ticket-config:** Wird der Panel- oder Status-Kanal geändert, bleibt die alte Nachricht im alten Kanal stehen (von Hand löschen). Team-Rollen dürfen weder `@everyone` noch von Discord oder Integrationen verwaltete Rollen (Bot-, Booster-Rollen) sein.
- **Speicher:** Rollen, Einstellungen und offene Tickets liegen in `data/tickets.json`. Auf Altare prüfen, ob `data/` ein Deployment überlebt. Wenn nicht, die Umgebungsvariable `TICKETS_DATA_PATH` auf einen persistenten Pfad setzen. Sonst sind nach jedem Deploy Rollen, Einstellungen und offene Tickets weg (offene Ticket-Kanäle können dann von Admins über `Schließen` gelöscht werden).
- **Banner (optional):** Bild unter `assets/support.png` ablegen, dann erscheint es im Panel. Ohne Bild läuft alles ohne Banner.
- **Aufräumen:** Nach erfolgreichem Test können das alte GalaxyBot-Panel und der PowerBot-Status entfernt werden.
