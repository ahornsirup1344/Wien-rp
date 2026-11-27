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
# Wochentag (Mo=0) -> (Beginn, Ende) in Minuten seit Mitternacht; 1440 steht für Mitternacht am Ende.
# None bedeutet: an dem Tag gibt es keinen Support.
Hours = dict[int, tuple[int, int] | None]
DEFAULT_HOURS: Hours = {
    0: (16 * 60, 20 * 60),
    1: (16 * 60, 20 * 60),
    2: (16 * 60, 20 * 60),
    3: (16 * 60, 20 * 60),
    4: (16 * 60, 24 * 60),
    5: (8 * 60, 24 * 60),
    6: (8 * 60, 20 * 60),
}
_DAY_ALIASES = {
    "mo": 0, "montag": 0,
    "di": 1, "dienstag": 1,
    "mi": 2, "mittwoch": 2,
    "do": 3, "donnerstag": 3,
    "fr": 4, "freitag": 4,
    "sa": 5, "samstag": 5,
    "so": 6, "sonntag": 6,
}
_CLOSED_WORDS = {"-", "–", "geschlossen", "zu"}
_RANGE_RE = re.compile(r"(\d{1,2}):(\d{2})\s*[-–]\s*(\d{1,2}):(\d{2})")


def _clock(minutes: int) -> str:
    minutes %= 1440  # 1440 (Mitternacht am Ende) wird als 00:00 angezeigt
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def is_support_time(now: datetime, hours: Hours | None = None) -> bool:
    """Halboffenes Fenster [Beginn, Ende). Naive Zeiten gelten als Wiener Ortszeit.

    `hours` ersetzt die Standardzeiten (Wochentag -> (Beginn, Ende) in Minuten | None)."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=VIENNA)
    else:
        now = now.astimezone(VIENNA)
    window = (DEFAULT_HOURS if hours is None else hours).get(now.weekday())
    if window is None:
        return False
    start, end = window
    return start <= now.hour * 60 + now.minute < end


def support_hours_lines(hours: Hours | None = None) -> list[str]:
    table = DEFAULT_HOURS if hours is None else hours
    lines = []
    for index, name in enumerate(_DAYS):
        window = table.get(index)
        if window is None:
            lines.append(f"{name}: geschlossen")
        else:
            lines.append(f"{name}: {_clock(window[0])}–{_clock(window[1])} Uhr")
    return lines


def hours_to_text(hours: Hours) -> str:
    """Sieben Zeilen 'Montag: 16:00-20:00' (Gegenstück zu parse_hours, z. B. zum Vorbefüllen)."""
    lines = []
    for index, name in enumerate(_DAYS):
        window = hours.get(index)
        lines.append(f"{name}: geschlossen" if window is None else f"{name}: {_clock(window[0])}-{_clock(window[1])}")
    return "\n".join(lines)


def _parse_time(hour: str, minute: str, *, is_end: bool) -> int | None:
    h, m = int(hour), int(minute)
    if m > 59 or h > 24 or (h == 24 and (m != 0 or not is_end)):
        return None
    return h * 60 + m


def parse_hours(text: str) -> Hours:
    """Liest sieben Zeilen wie 'Montag: 16:00-20:00' ein. Wirft ValueError mit deutscher Meldung.

    Leerzeilen werden ignoriert; 'Zeile N' zählt aber die Zeilen des Eingabetexts. 00:00 (oder 24:00)
    als Ende bedeutet Mitternacht; '-', 'geschlossen' oder 'zu' bedeutet: kein Support an dem Tag."""
    result: Hours = {}
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        day_text, colon, rest = line.partition(":")
        if not colon:
            raise ValueError(f"Zeile {number}: Ungültiges Format. Erwartet z. B. „Montag: 16:00-20:00“.")
        day = _DAY_ALIASES.get(day_text.strip().lower())
        if day is None and re.search(r"\d", day_text):  # z. B. "Montag 16:00-20:00" (Doppelpunkt vergessen)
            raise ValueError(f"Zeile {number}: Ungültiges Format. Erwartet z. B. „Montag: 16:00-20:00“.")
        if day is None:
            raise ValueError(f"Zeile {number}: Unbekannter Tag „{day_text.strip()}“.")
        if day in result:
            raise ValueError(f"Zeile {number}: Tag doppelt: {_DAYS[day]}.")
        rest = re.sub(r"\s*uhr\b", "", rest.strip(), flags=re.IGNORECASE).strip()
        if rest.lower() in _CLOSED_WORDS:
            result[day] = None
            continue
        match = _RANGE_RE.fullmatch(rest)
        start = _parse_time(match[1], match[2], is_end=False) if match else None
        end = _parse_time(match[3], match[4], is_end=True) if match else None
        if start is None or end is None:
            raise ValueError(
                f"Zeile {number}: Ungültige Uhrzeit „{rest}“. Erwartet z. B. 16:00-20:00 "
                f"(Uhrzeiten von 00:00 bis 24:00) oder „geschlossen“."
            )
        if end == 0:
            end = 1440  # 00:00 als Ende = Mitternacht
        if end <= start:
            raise ValueError(f"Zeile {number}: Ende muss nach dem Start liegen (00:00 als Ende = Mitternacht).")
        result[day] = (start, end)
    missing = [name for index, name in enumerate(_DAYS) if index not in result]
    if missing:
        raise ValueError(f"Es fehlen Tage: {', '.join(missing)}.")
    return result


def hours_to_json(hours: Hours) -> dict[str, list[int] | None]:
    """JSON-tauglich: Wochentag als String-Schlüssel, Zeitfenster als Liste [Beginn, Ende]."""
    result: dict[str, list[int] | None] = {}
    for day, window in hours.items():
        if window is None:
            result[str(day)] = None
        elif isinstance(window, (list, tuple)) and len(window) == 2:
            result[str(day)] = [window[0], window[1]]
        else:
            raise ValueError(f"Tag {day}: Zeitfenster muss ein Paar (Beginn, Ende) sein")
    return result


def hours_from_json(raw) -> Hours | None:
    """Gegenstück zu hours_to_json. Gibt None zurück, wenn die Daten nicht lückenlos und gültig sind."""
    if not isinstance(raw, dict):
        return None
    result: Hours = {}
    for key, value in raw.items():
        try:
            day = int(key)
        except (TypeError, ValueError):
            return None
        if day not in range(7) or day in result:
            return None
        if value is None:
            result[day] = None
            continue
        if (
            not isinstance(value, (list, tuple))
            or len(value) != 2
            or not all(isinstance(v, int) and not isinstance(v, bool) for v in value)
            or not 0 <= value[0] < value[1] <= 1440
        ):
            return None
        result[day] = (value[0], value[1])
    return result if len(result) == 7 else None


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
# Erlaubte Einstellungen im Store (Schlüssel "settings" in der JSON-Datei).
_CHANNEL_SETTINGS = ("category_id", "panel_channel_id", "status_channel_id", "feedback_channel_id", "waiting_room_id")
_LIMIT_SETTINGS = tuple(f"limit_{key}" for key in CATEGORIES)
LIMIT_MIN, LIMIT_MAX = 1, 50


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _normalize_setting(key: str, value):
    """Prüft einen Einstellungswert und gibt die interne Form zurück. Wirft ValueError, wenn ungültig."""
    if key in _CHANNEL_SETTINGS:
        if not _is_int(value):
            raise ValueError(f"{key}: ganze Zahl erwartet")
        return value
    if key in _LIMIT_SETTINGS:
        if not _is_int(value) or not LIMIT_MIN <= value <= LIMIT_MAX:
            raise ValueError(f"{key}: Zahl von {LIMIT_MIN} bis {LIMIT_MAX} erwartet")
        return value
    if key == "hours":
        # Eingabe kann die interne Form (int-Schlüssel) oder die JSON-Form sein.
        hours = hours_from_json(hours_to_json(value)) if isinstance(value, dict) else None
        if hours is None:
            raise ValueError("hours: sieben gültige Tage erwartet")
        return hours
    raise ValueError(f"Unbekannte Einstellung: {key}")


class TicketStore:
    """Offene Tickets, Support-Rollen und Einstellungen in einer JSON-Datei (atomar geschrieben)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._tickets: list[dict] = []
        self._roles: dict[str, int] = {}
        self._settings: dict = {}

    def load(self) -> None:
        self._tickets, self._roles, self._settings = [], {}, {}
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return  # noch keine Datei: leer starten
        except UnicodeDecodeError:
            self._set_aside_corrupt()  # kein gültiges UTF-8: wie jede andere kaputte Datei behandeln
            return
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
        settings = data.get("settings")
        if isinstance(tickets, list):
            self._tickets = [t for t in tickets if self._valid_ticket(t)]
        if isinstance(roles, dict):
            self._roles = {str(k): v for k, v in roles.items() if isinstance(v, int)}
        if isinstance(settings, dict):
            for key, value in settings.items():
                try:
                    self._settings[key] = _normalize_setting(key, hours_from_json(value) if key == "hours" else value)
                except ValueError:
                    pass  # ungültige oder unbekannte Einstellung verwerfen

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
            {"tickets": self._tickets, "roles": self._roles, "settings": self._settings_json()},
            ensure_ascii=False,
            indent=2,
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

    # --- Einstellungen (Kanäle, Limits, Supportzeiten) ---
    def _settings_json(self) -> dict:
        data = dict(self._settings)
        if "hours" in data:
            data["hours"] = hours_to_json(data["hours"])
        return data

    def get_setting(self, key: str, default=None):
        return self._settings.get(key, default)

    def set_setting(self, key: str, value) -> None:
        self.set_settings({key: value})

    def set_settings(self, mapping: dict) -> None:
        """Setzt mehrere Einstellungen mit nur einem Schreibvorgang (alles oder nichts)."""
        normalized = {key: _normalize_setting(key, value) for key, value in mapping.items()}
        self._commit_settings(lambda settings: settings.update(normalized))

    def clear_setting(self, key: str) -> None:
        if key in self._settings:
            self._commit_settings(lambda settings: settings.pop(key, None))

    def _commit_settings(self, change) -> None:
        """Ändert die Einstellungen und speichert. Schlägt das Speichern fehl, bleibt der alte Stand."""
        backup = dict(self._settings)
        change(self._settings)
        try:
            self.save()
        except BaseException:
            self._settings = backup
            raise

    def limit_for(self, category_key: str) -> int:
        """Gespeichertes Limit der Kategorie, sonst der Standard aus CATEGORIES."""
        return self._settings.get(f"limit_{category_key}", CATEGORIES[category_key].limit)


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
