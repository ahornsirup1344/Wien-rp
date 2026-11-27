# Ticket-System Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Das Ticket-System des Wien-Servers (Panel, Tickets, Bewertung, Support-Status, Warteraum) im eigenen Bot nachbauen.

**Architecture:** Zwei neue Dateien. `tickets_core.py` enthält die reine Logik ohne Discord (CaseID, Support-Zeiten, JSON-Speicher, Auslastung) und ist per pytest testbar. `tickets_system.py` enthält alles mit discord.py (Views, Commands, Status-Schleife) und wird wie `roles_system.py` per `register()` in `main.py` eingehängt.

**Tech Stack:** Python 3.12+, discord.py >= 2.4, pytest (nur Tests), `zoneinfo` (Europe/Vienna).

**Spec:** `docs/superpowers/specs/2026-11-27-ticket-system-design.md`

## Global Constraints

- Neue Dateien im Hauptordner neben `main.py`, Startbefehl bleibt `python main.py`; `requirements.txt` nur ändern, wenn nötig (pytest gehört nicht rein).
- Deutsche Texte, Embed-Stil wie in `roles_system.py` (`PURPLE = 0x8B3DFF`, Footer "Wien RP • …").
- Feste IDs wie im Spec, jeweils per Umgebungsvariable überschreibbar: Server `1513926559252218069`, Support-Kategorie `1513926562318123130`, Ticket-Kanal `1513926562318123131`, Status-Kanal `1517600744277278822`, Feedback-Kanal `1518989075070193934`, Warteraum `1513926562318123132`.
- Kategorien: `general` ("Allgemeines Ticket", Beschreibung "Hilfe bei Fragen, Problemen und Anliegen.") und `lead` ("Leitungsebene", Beschreibung "Nur für wichtige Anliegen und Beschwerden."). Limit 5 offene Tickets pro Kategorie.
- CaseID: `#T-` plus 10 Zeichen aus dem Captcha-Alphabet (`captcha.ALPHABET`).
- Kanalname `willkommen-<username>`, Buttons `Schließen`, `Übernehmen`, `Schließungs-Anfrage`; Ersteller bekommt bei `Schließen` die ephemere Meldung "Du kannst diese Aktion nicht ausführen, weil du der Ticket Ersteller bist".
- Support-Zeiten (Europe/Vienna): Mo–Do 16:00–20:00, Fr 16:00–00:00, Sa 08:00–00:00, So 08:00–20:00.
- Persistente Views mit `custom_id` im Muster `wienrp:ticket:<aktion>`, Speicher in `data/tickets.json` (`data/` ist gitignored).
- Keine Tokens in Code oder Commits.

## Review Focus

- Ticket-Kanal wurde von Hand gelöscht: Eintrag im Speicher darf die Auslastung nicht dauerhaft blockieren (beim Erstellen werden Einträge ohne existierenden Kanal ignoriert/entfernt).
- Person öffnet zweimal schnell hintereinander ein Ticket derselben Kategorie: nur eins entsteht.
- Username mit Sonderzeichen oder Emojis ergibt einen ungültigen Kanalnamen: Name wird bereinigt, Fallback `willkommen-<user-id>`.
- Bot-Neustart mit offenen Tickets: Buttons funktionieren weiter, Speicher wird sauber geladen; fehlende oder kaputte `data/tickets.json` führt nicht zum Absturz.
- Support-Zeit um Mitternacht (Fr/Sa bis 00:00): 23:59 gilt als Support-Zeit, 00:00 nicht, Montag 00:30 nicht.

---

### Task 1: Reine Logik in `tickets_core.py`

**Files:**
- Create: `tickets_core.py`, `tests/test_tickets_core.py`

**Interfaces:**
- Produces:
  - `CATEGORIES: dict[str, Category]` mit `Category(key: str, label: str, description: str, limit: int)`
  - `new_case_id() -> str` (`#T-` + 10 Zeichen)
  - `is_support_time(now: datetime) -> bool` und `support_hours_lines() -> list[str]` (Mo–So Zeilen wie `Montag: 16:00–20:00 Uhr`, Fr/Sa `…–00:00 Uhr`)
  - `channel_name_for(username: str, user_id: int) -> str`
  - `class TicketStore(path: Path)`: `load()`, `add(ticket: dict)`, `get_by_channel(channel_id: int) -> dict | None`, `remove(channel_id: int)`, `open_tickets(category: str | None = None) -> list[dict]`, `set_roles(category: str, role_id: int)`, `role_id(category: str) -> int | None`, `save()`. Ein Ticket-Dict hat `case_id, channel_id, user_id, category, created_at (ISO-String), claimed_by (int | None)`.
  - `load_percent(open_count: int, limit: int) -> int`

- [ ] **Step 1: Failing Tests schreiben** in `tests/test_tickets_core.py`: `test_case_id_format` (Regex `^#T-[A-Z2-9]{10}$` ohne `I`, `L`, `O`, `0`, `1`), `test_support_time_boundaries` (Freitag 23:59 True, Samstag 00:00 False, Montag 15:59 False, Montag 16:00 True, Montag 20:00 False, Sonntag 08:00 True), `test_support_hours_lines_has_seven_days`, `test_channel_name_sanitizes` (`"Max Müller 😀"` → `willkommen-max-mueller`, nur Emojis → `willkommen-<id>`, Länge ≤ 100), `test_store_roundtrip` (add, neu laden, get_by_channel, remove, open_tickets nach Kategorie), `test_store_survives_missing_and_corrupt_file`, `test_load_percent` (`0/5 → 0`, `2/5 → 40`, `5/5 → 100`).
- [ ] **Step 2: Tests laufen lassen**, erwartet FAIL (Modul fehlt): `python -m pytest tests/test_tickets_core.py -v`
- [ ] **Step 3: `tickets_core.py` implementieren** nach den Signaturen oben. Der Speicher schreibt atomar (temporäre Datei plus `os.replace`), legt `data/` an und startet bei fehlender oder kaputter Datei leer.
- [ ] **Step 4: Tests laufen lassen**, erwartet alle PASS.
- [ ] **Step 5: Commit** `git add tickets_core.py tests/test_tickets_core.py && git commit -m "Add ticket core logic and store"`

### Task 2: Panel und Ticket erstellen in `tickets_system.py`

**Files:**
- Create: `tickets_system.py`

**Interfaces:**
- Consumes: Alles aus `tickets_core` (Task 1).
- Produces:
  - `store: TicketStore` (Modulvariable, Pfad `data/tickets.json`), Konstanten für alle IDs aus den Global Constraints.
  - `panel_embed(store) -> discord.Embed` (Titel "SUPPORT", Auslastungszeilen pro Kategorie `Verfügbar x/5 (y%)`), `class TicketPanelView(discord.ui.View)` mit persistentem Select `wienrp:ticket:category`.
  - `ticket_embed(ticket: dict, guild) -> discord.Embed` (Titel "Allgemeiner Support" bzw. Leitungsebene, Felder CaseID, Kategorie, Ersteller, optional Bearbeiter).
  - `async create_ticket(interaction, category_key: str) -> None`
  - `register(client, tree)`, `async ensure_all_panels(client)` (analog `roles_system`).

- [ ] **Step 1: Panel-Embed und View schreiben**, Texte wie im Spec (Begrüßung, "Ticket Auslastung", Hinweis auf Screenshots und Videos). Ohne Banner, wenn `assets/support.png` fehlt (wie `banner_file` in `main.py`).
- [ ] **Step 2: `create_ticket` implementieren:** Limit prüfen und doppelte Tickets derselben Person abfangen (Prüfung und Eintrag unter einem `asyncio.Lock`, Einträge ohne existierenden Kanal vorher aufräumen). Kanal mit `guild.create_text_channel(name, category=…, overwrites=…)` unter der Support-Kategorie; Rechte: `@everyone` nein, Ersteller und Team-Rolle der Kategorie (aus `store.role_id`) ja, Bot ja. Ticket-Embed mit den drei Buttons posten (Buttons folgen in Task 3, hier mit Platzhalter-View), Antwort ephemer mit Kanal-Link.
- [ ] **Step 3: `ensure_all_panels` und Command `/ticket-panel`** (Admin, nur Server) wie in `roles_system.py`; ohne gesetzte Team-Rolle für eine Kategorie weist `create_ticket` mit "Das Team ist noch nicht eingerichtet" ephemer ab.
- [ ] **Step 4: Prüfen:** `python -c "import tickets_system"` läuft ohne Fehler.
- [ ] **Step 5: Commit** `git add tickets_system.py && git commit -m "Add ticket panel and ticket creation"`

### Task 3: Ticket-Buttons, Schließen und Bewertung

**Files:**
- Modify: `tickets_system.py`

**Interfaces:**
- Consumes: `store`, `ticket_embed`, `create_ticket` aus Task 2.
- Produces: `class TicketView(discord.ui.View)` (persistent, Buttons `wienrp:ticket:close`, `:claim`, `:request_close`), `class CloseRequestView`, `class RatingView(ticket: dict)` (Sterne 1–5), `async finish_ticket(channel, ticket, rating: int | None)`.

- [ ] **Step 1: Team-Prüfung als Hilfsfunktion** `is_team(member, ticket) -> bool` (Rolle der Ticket-Kategorie oder Administrator).
- [ ] **Step 2: Buttons umsetzen:** `Übernehmen` nur Team, setzt `claimed_by`, speichert und aktualisiert das Embed, zweites Mal zeigt wer es hat. `Schließungs-Anfrage` nur Ersteller, postet im Ticket eine Nachricht an die Team-Rolle mit Bestätigen/Ablehnen (nur Team darf bestätigen). `Schließen` nur Team, Ersteller bekommt die ephemere Fehlermeldung aus den Constraints.
- [ ] **Step 3: Schließen-Ablauf:** Bei Bestätigung Sterne-Auswahl (`RatingView`) für den Ersteller im Ticket, Zeitlimit 5 Minuten. `finish_ticket` postet im Feedback-Kanal "Eine neue Ticket Bewertung" (CaseID, Ersteller, `⭐`×Sterne `(n)`, Bearbeitungszeit als `2h 25m 30s` bzw. `54s`, Zeitpunkt, Kategorie), entfernt den Eintrag aus dem Speicher und löscht den Kanal nach 5 Sekunden. Ohne Bewertung nach Zeitlimit: Kanal wird gelöscht, kein Feedback-Embed.
- [ ] **Step 4: `client.add_view(TicketView())` und `TicketPanelView()` in `register`** ergänzen, damit Buttons nach Neustart weiter funktionieren.
- [ ] **Step 5: Prüfen:** `python -c "import tickets_system"` läuft; ein kleiner Test `test_duration_format` in `tests/test_tickets_core.py` für `format_duration(seconds: int) -> str` (`54 → "54s"`, `9330 → "2h 35m 30s"`) wird zuerst geschrieben, schlägt fehl, dann wird `format_duration` in `tickets_core.py` ergänzt; `python -m pytest -v` PASS.
- [ ] **Step 6: Commit** `git add -A tickets_system.py tickets_core.py tests && git commit -m "Add ticket buttons, closing and rating"`

### Task 4: Status, Warteraum, Setup-Command und Anbindung

**Files:**
- Modify: `tickets_system.py`, `main.py`

**Interfaces:**
- Consumes: `is_support_time`, `support_hours_lines`, `load_percent`, `store`.
- Produces: `status_embed(guild) -> discord.Embed`, `async update_status(client)`, Task-Schleife alle 5 Minuten, Command `/ticket-setup`.

- [ ] **Step 1: `status_embed` bauen:** Titel "Support-Infos", Support-Rolle (Rolle der Kategorie `general`), Auslastung in Prozent je Kategorie, Online-Team (Mitglieder mit Support-Rolle und Status nicht offline), Voice-Support (Warteraum-Mention), Zeiten aus `support_hours_lines()`, Footer "Zuletzt aktualisiert: <Zeitpunkt>".
- [ ] **Step 2: `update_status`:** bearbeitet die vorhandene Bot-Nachricht im Status-Kanal (Suche nach Titel in den letzten 50 Nachrichten, sonst neu posten) und setzt den Warteraum-Namen auf `🎫︱🟢 Warteraum` bzw. `🎫︱🔴 Warteraum`, nur wenn sich der Name ändert. `discord.ext.tasks.loop(minutes=5)` startet in `ensure_all_panels`, nicht doppelt bei Reconnects.
- [ ] **Step 3: `/ticket-setup`** (Admin, nur Server) mit Parametern `support_rolle` und `leitung_rolle` (`discord.Role`), speichert über `store.set_roles`, antwortet ephemer mit der Bestätigung.
- [ ] **Step 4: In `main.py`** `import tickets_system`, in `setup_hook` zusätzlich `tickets_system.register(client, tree)` vor `tree.sync()`, in `on_ready` zusätzlich `await tickets_system.ensure_all_panels(client)`. Der Bot bekommt keinen Presence-Intent: `status_embed` listet alle Mitglieder der Support-Rolle (Zeile "Team"), nicht nur die Online-Mitglieder. Das Embed braucht den bestehenden Members-Intent.
- [ ] **Step 5: Prüfen:** `python -c "import main"` ohne Fehler, `python -m pytest -v` PASS.
- [ ] **Step 6: Commit** `git add -A main.py tickets_system.py && git commit -m "Add support status, waiting room and ticket setup"`

### Task 5: Manuelle Prüfung auf dem Server

**Files:** keine Änderungen, nur eine Checkliste in der Antwort an den Nutzer.

- [ ] **Step 1: Bot lokal mit Test-Token starten** (`TOKEN` als Umgebungsvariable) und Rechte prüfen: Kanäle verwalten, Rollen sehen, Nachrichten senden, Embeds.
- [ ] **Step 2: `/ticket-setup` ausführen, `/ticket-panel` posten, Ticket öffnen, Übernehmen, Schließungs-Anfrage, Schließen, Bewertung geben.** Erwartet: Kanal entsteht und verschwindet, Feedback-Embed erscheint, Status-Embed und Warteraum-Name aktualisieren sich.
- [ ] **Step 3: Ergebnisse berichten**, mit allem, was nicht geprüft werden konnte.

---

## Self-Review

- **Spec-Abdeckung:** Panel/Dropdown/Auslastung (Task 2), Ticket-Kanal mit CaseID und Buttons (2, 3), Bewertung und Feedback-Kanal (3), Support-Status und Warteraum (4), Team-Rollen per Command (4), Speicher mit Fallback (1; der Fallback "Eintrag aus dem Embed lesen" ist bewusst weggelassen, siehe unten), Anbindung (4).
- **Abweichung vom Spec:** Der im Spec genannte Fallback (CaseID und Ersteller aus dem Embed lesen) wird nicht gebaut. Fehlt ein Eintrag, sagt der Button "Dieses Ticket ist nicht mehr im System" ephemer. Das ist einfacher und genügt, solange `data/` nicht zurückgesetzt wird.
- **Online-Team:** Ohne Presence-Intent kann der Bot nicht wissen, wer online ist. Das Embed listet daher die Mitglieder der Support-Rolle; der Spec ("Online-Team") wird so nur abgeschwächt umgesetzt.
