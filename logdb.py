"""Log-Datenbank (SQLite): Verifizierung, Beitritte, Austritte, Ping-Rollen.

Gespeichert werden nur Ereignis, Zeit, Nutzer-ID und Name. Captcha-Codes und
eingegebene Codes werden nie geloggt.

Pfad per Umgebungsvariable LOG_DB_PATH änderbar (Standard: data/log.db).
Achtung bei Altare: Dateien im Projektordner werden bei einem Deployment ersetzt.
Für dauerhafte Logs LOG_DB_PATH auf einen persistenten Speicher zeigen lassen.
"""
import asyncio
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(os.environ.get("LOG_DB_PATH", Path(__file__).parent / "data" / "log.db"))

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        TEXT    NOT NULL,
    guild_id  INTEGER,
    user_id   INTEGER,
    username  TEXT,
    event     TEXT    NOT NULL,
    details   TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_events_user  ON events (user_id);
CREATE INDEX IF NOT EXISTS idx_events_event ON events (event);
CREATE INDEX IF NOT EXISTS idx_events_ts    ON events (ts);
"""


def _connect() -> sqlite3.Connection:
    return sqlite3.connect(DB_PATH, timeout=10)


def init() -> bool:
    """Legt Ordner und Tabelle an. Gibt False zurück, wenn die DB nicht nutzbar ist."""
    try:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        with closing(_connect()) as conn:
            conn.executescript(_SCHEMA)
            conn.commit()
        print(f"[logdb] bereit: {DB_PATH}", flush=True)
        return True
    except Exception as exc:  # Logging darf den Bot nie stoppen
        print(f"[logdb] DB nicht nutzbar ({exc!r}), es wird nicht geloggt.", flush=True)
        return False


def user_fields(user) -> tuple:
    """Holt (id, name) aus einem Member/User, tolerant gegenüber fehlenden Feldern."""
    if user is None:
        return None, None
    return getattr(user, "id", None), getattr(user, "name", None) or str(getattr(user, "id", ""))


def log(event: str, user_id=None, username=None, guild_id=None, details: str = "") -> None:
    try:
        with closing(_connect()) as conn:
            conn.execute(
                "INSERT INTO events (ts, guild_id, user_id, username, event, details) VALUES (?,?,?,?,?,?)",
                (datetime.now(timezone.utc).isoformat(timespec="seconds"), guild_id, user_id, username, event, details),
            )
            conn.commit()
    except Exception as exc:
        print(f"[logdb] Eintrag fehlgeschlagen ({event}): {exc!r}", flush=True)


async def alog(event: str, user=None, guild_id=None, details: str = "") -> None:
    """Asynchron loggen, ohne den Event-Loop zu blockieren."""
    user_id, username = user_fields(user)
    await asyncio.to_thread(log, event, user_id, username, guild_id, details)


def recent(limit: int = 15, user_id=None, event=None) -> list:
    query = "SELECT ts, user_id, username, event, details FROM events"
    where, params = [], []
    if user_id is not None:
        where.append("user_id = ?")
        params.append(user_id)
    if event:
        where.append("event = ?")
        params.append(event)
    if where:
        query += " WHERE " + " AND ".join(where)
    query += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    try:
        with closing(_connect()) as conn:
            return conn.execute(query, params).fetchall()
    except Exception as exc:
        print(f"[logdb] Lesen fehlgeschlagen: {exc!r}", flush=True)
        return []


def counts() -> list:
    try:
        with closing(_connect()) as conn:
            return conn.execute(
                "SELECT event, COUNT(*) FROM events GROUP BY event ORDER BY COUNT(*) DESC"
            ).fetchall()
    except Exception as exc:
        print(f"[logdb] Zählen fehlgeschlagen: {exc!r}", flush=True)
        return []
