# Admin-Config für das Ticket-System (kurzes Design)

Datum: 2026-11-27 · Größe: kleine Erweiterung von `tickets_system.py` / `tickets_core.py`

## Warum

Rollen, Kanäle, Limits und Support-Zeiten stehen heute im Code oder in Umgebungsvariablen. Der
Server-Owner soll sie selbst im Discord ändern können, ohne Code, Deploy oder Altare-Konsole.

## Umfang (vom Nutzer gewählt: "Nur Ticket-System")

Ein Befehl `/ticket-config` (nur Administratoren und Server-Owner) öffnet ein ephemeres Panel mit
dem aktuellen Stand und Buttons:

- **Rollen:** Support-Rolle und Leitungs-Rolle (RoleSelect je Kategorie, ersetzt `/ticket-setup`
  nicht, nutzt aber denselben Speicher).
- **Kanäle:** Ticket-Kategorie (Support), Panel-Kanal, Status-Kanal, Feedback-Kanal, Warteraum
  (Sprachkanal), je ein ChannelSelect.
- **Limits:** Modal mit je einer Zahl (1–50) für "Allgemeines Ticket" und "Leitungsebene".
- **Support-Zeiten:** Modal mit sieben Zeilen `Montag: 16:00-20:00` (`00:00` als Ende = Mitternacht,
  `-` oder `geschlossen` = kein Support an dem Tag). Fehlerhafte Eingabe wird mit klarer Meldung abgelehnt.
- **Panel neu posten / Status aktualisieren:** wendet Änderungen sofort an.

## Festlegungen

- Speicherort: dieselbe `tickets.json` im Store unter einem Schlüssel `settings`. Umgebungsvariablen
  und feste IDs bleiben die Standardwerte, gespeicherte Werte haben Vorrang.
- Alle Stellen in `tickets_system.py`, die bisher die ID-Konstanten oder `Category.limit` nutzen,
  lesen ab jetzt über Hilfsfunktionen (gespeicherter Wert, sonst Standard). Support-Zeiten werden
  an `is_support_time` und `support_hours_lines` übergeben (Standard = bisherige Zeiten).
- Berechtigung: `default_permissions(administrator=True)`, `guild_only` und eine Laufzeitprüfung
  (Administrator oder Server-Owner), weil Servereinstellungen die Command-Rechte überschreiben können.
- Keine Änderung an Willkommen/Abschied/Verify/Ping (ausdrücklich nicht im Umfang).

## Nicht-Ziele

Web-Dashboard, Konfiguration anderer Systeme, Mehrserver-Betrieb, Mehrsprachigkeit.

## Offen für den Bauenden

Aufbau der Views, Embed-Layout, Fehlermeldungen im Stil der bestehenden Texte.
