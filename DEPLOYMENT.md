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
- **Umgebungsvariablen:** `DISCORD_TOKEN` (nur in der Altare-Konsole eintragen)

## Wichtig

- Den Discord-Token **nie** ins Repo committen. Er gehört nur in die Umgebungsvariablen bei Altare.
- Lokal den Token in einer `.env` halten und diese per `.gitignore` ausschließen.
- Der Bot braucht eine `requirements.txt` und die Startdatei `main.py` im Hauptordner, sonst schlägt das Deploy fehl.
