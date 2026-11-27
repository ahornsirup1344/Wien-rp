"""Reine Logik für das Ticket-System (ohne Discord): Case-IDs, Supportzeiten,
Kanalnamen, Speicher und Auslastung."""
import json
import os
import random
import re
import tempfile
from dataclasses import dataclass
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from captcha import ALPHABET

VIENNA = ZoneInfo("Europe/Vienna")


@dataclass(frozen=True)
class Category:
    key: str
    label: str
    description: str
    limit: int  # maximal gleichzeitig offene Tickets in dieser Kategorie (alle Mitglieder zusammen)


CATEGORIES: dict[str, Category] = {
    "general": Category(
        "general", "Allgemeines Ticket", "Hilfe bei Fragen, Problemen und Anliegen.", 5
    ),
    "lead": Category(
        "lead", "Leitungsebene", "Nur für wichtige Anliegen und Beschwerden.", 5
    ),
}

# --- Case-ID -----------------------------------------------------------------
CASE_ID_LENGTH = 10
_rng = random.SystemRandom()


def new_case_id() -> str:
    return "#T-" + "".join(_rng.choice(ALPHABET) for _ in range(CASE_ID_LENGTH))


# --- Supportzeiten (Europe/Vienna) -------------------------------------------
_DAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
# Wochentag (Mo=0) -> (Beginn, Ende) in Stunden; 24 steht für Mitternacht.
_HOURS = {
    0: (16, 20),
    1: (16, 20),
    2: (16, 20),
    3: (16, 20),
    4: (16, 24),
    5: (8, 24),
    6: (8, 20),
}


def is_support_time(now: datetime) -> bool:
    """Halboffenes Fenster [Beginn, Ende). Naive Zeiten gelten als Wiener Ortszeit."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=VIENNA)
    else:
        now = now.astimezone(VIENNA)
    start, end = _HOURS[now.weekday()]
    minutes = now.hour * 60 + now.minute
    return start * 60 <= minutes < end * 60


def support_hours_lines() -> list[str]:
    lines = []
    for index, name in enumerate(_DAYS):
        start, end = _HOURS[index]
        lines.append(f"{name}: {start:02d}:00–{end % 24:02d}:00 Uhr")
    return lines


def waiting_room_name(is_open: bool) -> str:
    """Name des Voice-Warteraums: grün während der Supportzeiten, sonst rot."""
    return f"🎫︱{'🟢' if is_open else '🔴'} Warteraum"


# --- Kanalname ---------------------------------------------------------------
_PREFIX = "willkommen-"
_MAX_CHANNEL_NAME = 100
_TRANSLIT = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


def channel_name_for(username: str, user_id: int) -> str:
    clean = username.lower().translate(_TRANSLIT)
    clean = re.sub(r"[^a-z0-9]+", "-", clean).strip("-")
    clean = clean[: _MAX_CHANNEL_NAME - len(_PREFIX)].strip("-")
    return _PREFIX + (clean or str(user_id))


# --- Speicher ----------------------------------------------------------------
class TicketStore:
    """Offene Tickets und Support-Rollen in einer JSON-Datei (atomar geschrieben)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._tickets: list[dict] = []
        self._roles: dict[str, int] = {}

    def load(self) -> None:
        self._tickets, self._roles = [], {}
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return  # noch keine Datei: leer starten
        except OSError as exc:
            print(f"[tickets] {self.path} konnte nicht gelesen werden: {exc}", flush=True)
            return
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            self._set_aside_corrupt()
            return
        tickets = data.get("tickets")
        roles = data.get("roles")
        if isinstance(tickets, list):
            self._tickets = [t for t in tickets if self._valid_ticket(t)]
        if isinstance(roles, dict):
            self._roles = {str(k): v for k, v in roles.items() if isinstance(v, int)}

    @staticmethod
    def _valid_ticket(ticket) -> bool:
        return (
            isinstance(ticket, dict)
            and isinstance(ticket.get("channel_id"), int)
            and not isinstance(ticket.get("channel_id"), bool)
            and isinstance(ticket.get("category"), str)
            and "user_id" in ticket
        )

    def _set_aside_corrupt(self) -> None:
        """Kaputte Datei als <name>.corrupt beiseitelegen, damit sie nicht überschrieben wird."""
        target = self.path.with_name(self.path.name + ".corrupt")
        print(
            f"[tickets] WARNUNG: {self.path} ist beschädigt, wird nach {target.name} verschoben "
            f"und leer gestartet.",
            flush=True,
        )
        try:
            os.replace(self.path, target)
        except OSError:
            pass

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"tickets": self._tickets, "roles": self._roles}, ensure_ascii=False, indent=2
        )
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def add(self, ticket: dict) -> None:
        self._tickets.append(ticket)
        self.save()

    def get_by_channel(self, channel_id: int) -> dict | None:
        for ticket in self._tickets:
            if ticket["channel_id"] == channel_id:
                return ticket
        return None

    def remove(self, channel_id: int) -> None:
        self._tickets = [t for t in self._tickets if t["channel_id"] != channel_id]
        self.save()

    def remove_many(self, channel_ids: Iterable[int]) -> int:
        """Entfernt mehrere Tickets mit nur einem Schreibvorgang. Gibt die Anzahl zurück."""
        wanted = set(channel_ids)
        kept = [t for t in self._tickets if t["channel_id"] not in wanted]
        removed = len(self._tickets) - len(kept)
        if removed:
            self._tickets = kept
            self.save()
        return removed

    def open_tickets(self, category: str | None = None) -> list[dict]:
        return [t for t in self._tickets if category is None or t["category"] == category]

    def set_roles(self, category: str, role_id: int) -> None:
        self._roles[category] = role_id
        self.save()

    def set_roles_many(self, mapping: dict[str, int]) -> None:
        self._roles.update(mapping)
        self.save()

    def role_id(self, category: str) -> int | None:
        return self._roles.get(category)


# --- Auslastung --------------------------------------------------------------
def load_percent(open_count: int, limit: int) -> int:
    if limit <= 0:
        return 100
    return min(100, round(open_count / limit * 100))


# --- Dauer -------------------------------------------------------------------
def format_duration(seconds: int) -> str:
    """Sekunden als '2h 35m 30s'; Nullanteile entfallen, 0 ergibt '0s'."""
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    parts = []
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if secs or not parts:
        parts.append(f"{secs}s")
    return " ".join(parts)
