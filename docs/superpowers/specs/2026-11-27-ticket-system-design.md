# Ticket-System für den Wien RP Bot (Design)

Datum: 2026-11-27 · Größe: Projekt (eine neue Datei, kleine Anbindung in `main.py`)

## Warum

Das Ticket-System auf dem Wien-Server läuft aktuell über fremde Bots (GalaxyBot für Tickets und
Bewertungen, PowerBot für den Support-Status). Der eigene Bot "Wien Rp Bot" soll alles selbst
übernehmen, im gleichen Look und Ablauf, damit die Fremdbots wegfallen können.

## Was beobachtet wurde (Ist-Zustand auf dem Server)

- Kanal `🎫 Ticket`: Panel-Embed "SUPPORT" mit Banner, Dropdown "Wähle eine Kategorie …"
  (Allgemeines Ticket, Leitungsebene) und Auslastung pro Kategorie (`Verfügbar 0/5 (0%)`).
- Dropdown-Auswahl erstellt sofort ein Ticket, kein Formular.
- Ticket-Kanal `willkommen-<username>` in der Kategorie "Support", sichtbar nur für Ersteller und Team.
  Embed "Allgemeiner Support" mit CaseID (`#T-` + 10 Zeichen), Kategorie, Ersteller, Banner und den
  Buttons Schließen (nur Team), Übernehmen (Claim), Schließungs-Anfrage (Ersteller).
  Der Ersteller bekommt bei "Schließen" eine ephemere Fehlermeldung.
- Kanal `✨ Feedback`: "Eine neue Ticket Bewertung" mit CaseID, Ersteller, Sternen (1–5),
  Bearbeitungszeit, Zeitpunkt und Kategorie.
- Kanal `🎫 Support-Status`: sich selbst aktualisierendes Embed mit Support-Rolle, Auslastung in
  Prozent, Online-Team, Voice-Support-Kanal und Zeiten Montag bis Sonntag.
- Voice-Kanal `🎫︱🟢 Warteraum`, das 🟢 zeigt vermutlich, ob Support-Zeit ist.
- Nicht sichtbar (kein Zugriff): Ablauf nach dem Schließen, Sterne-Abfrage, Transkript, Team-Logs.

## Ziele

- Alles läuft im eigenen Bot, neue Datei `tickets_system.py` nach dem Muster von `roles_system.py`
  (persistente Views, `register()`, `ensure_*`-Funktionen, Admin-Slash-Commands).
- Funktional gleich zum Original: Panel mit Dropdown und Auslastung, Ticket-Kanal mit CaseID,
  Buttons Schließen / Übernehmen / Schließungs-Anfrage, Bewertung nach dem Schließen,
  Support-Status-Embed, Warteraum-Namen je nach Support-Zeit.
- Deutsche Texte, Wien-RP-Optik (Rot-Weiß-Rot bzw. das Lila der Panels).

## Nicht-Ziele

- Kein Web-Dashboard, keine Mehrserver-Unterstützung (feste Wien-Server-IDs wie in `roles_system.py`).
- Kein exaktes Pixel-Kopieren der Embeds von GalaxyBot/PowerBot.
- Das alte Panel von GalaxyBot wird nicht automatisch entfernt, das macht der Server-Admin.

## Festgelegte Eckdaten (IDs aus dem Server)

- Server: `1513926559252218069`
- Kategorie Support: `1513926562318123130`
- Panel-Kanal Ticket: `1513926562318123131`
- Support-Status-Kanal: `1517600744277278822`
- Feedback-Kanal: `1518989075070193934`
- Warteraum (Voice): `1513926562318123132`
- Max. offene Tickets: 5 pro Kategorie (wie im Original), Kategorien: Allgemeines Ticket, Leitungsebene.
- Alle IDs per Umgebungsvariable überschreibbar, wie bei den anderen Systemen.

## Ansätze

1. **Eigene Datei mit JSON-Speicher unter `data/`** (gewählt). Passt zum bestehenden Stil, kein
   zusätzlicher Dienst. Tickets (CaseID, Kanal, Ersteller, Kategorie, Claim, Zeitstempel) werden in
   `data/tickets.json` gehalten. `data/` ist schon in `.gitignore`.
   Nachteil: Wenn Altare das Dateisystem bei Deploys zurücksetzt, gehen offene Tickets im Speicher
   verloren (Kanäle bleiben aber bestehen).
2. **Kein Speicher, alles aus Kanal-Topics und Embeds lesen.** Kein Dateisystem nötig. Nachteil:
   fehleranfällig und umständlich, z. B. für Bearbeitungszeit und Claims.
3. **SQLite.** Robuster als JSON, aber für diese Größe unnötig und der Host ist ungeklärt.

Gewählt: Ansatz 1, mit einem Fallback: Fehlt der Eintrag zu einem Ticket-Kanal, wird CaseID und
Ersteller aus dem Embed der ersten Bot-Nachricht gelesen.

## Verhalten im Detail

- **Panel:** `/ticket-panel` postet es in den aktuellen Kanal, beim Start wird es im Ticket-Kanal
  einmalig sichergestellt (wie `ensure_panel`). Dropdown-Optionen mit Beschreibung wie im Original.
- **Ticket erstellen:** Prüft Limit (5 offene pro Kategorie) und dass die Person nicht schon ein
  offenes Ticket derselben Kategorie hat. Erstellt `willkommen-<username>` unter der Support-Kategorie,
  Rechte für Ersteller und Team-Rolle der Kategorie, postet Embed mit Buttons und eine kurze Antwort
  nur für den Ersteller mit Link zum Kanal.
- **Team-Rollen:** Pro Kategorie eine Rolle (Support, Leitungsebene). Gesetzt mit `/ticket-setup`
  (Admin) und in `data/tickets.json` gespeichert; die Rollen-IDs sind aus dem Server nicht auslesbar
  (kein Zugriff auf die Rollenliste), deshalb nicht fest im Code.
- **Übernehmen:** Nur Team. Setzt den Bearbeiter im Embed, ein zweites Übernehmen zeigt, wer es hat.
- **Schließungs-Anfrage:** Nur Ersteller. Postet im Ticket eine Nachricht an das Team mit Bestätigen
  und Ablehnen.
- **Schließen:** Nur Team (Ersteller bekommt die ephemere Fehlermeldung). Bewertung per Sterne-Buttons
  an den Ersteller, danach Feedback-Embed im Feedback-Kanal, Kanal wird nach kurzer Frist gelöscht.
  Ohne Bewertung nach Zeitlimit: Kanal wird trotzdem gelöscht, Feedback-Embed entfällt.
- **Support-Status:** Ein Embed im Support-Status-Kanal, wird alle paar Minuten aktualisiert
  (Auslastung in Prozent, Online-Team, Zeiten). Zeiten als Konstante im Code (Europe/Vienna).
- **Warteraum:** Name wechselt zwischen 🟢 und 🔴 je nach Support-Zeit, Rate-Limit-schonend (nur bei Änderung).

## Dem Bauenden überlassen

- Exakte Embed-Texte, Emojis, Farben und Footer im Stil der bestehenden Embeds.
- Aufteilung in Klassen und Hilfsfunktionen, Zeitzonen-Handling (`zoneinfo`).
- Format der CaseID (Zeichensatz wie im Captcha, ohne verwechselbare Zeichen).

## Offene Punkte für den Server-Admin (nicht blockierend)

- Die Rollen-IDs der Teams per `/ticket-setup` eintragen.
- Dem Bot Rechte geben: Kanäle verwalten, Rollen sehen, Nachrichten senden, Embed-Links.
- Das alte GalaxyBot-Panel und PowerBot-Status-Embed entfernen, sobald alles geprüft ist.
- Prüfen, ob Altare `data/` zwischen Deploys behält.
