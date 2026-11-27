import re
from datetime import datetime

from tickets_core import (
    CATEGORIES,
    TicketStore,
    channel_name_for,
    format_duration,
    is_support_time,
    load_percent,
    new_case_id,
    support_hours_lines,
    waiting_room_name,
)


def test_case_id_format():
    for _ in range(200):
        case_id = new_case_id()
        assert re.fullmatch(r"#T-[A-Z2-9]{10}", case_id)
        assert not set("ILO01") & set(case_id[3:])


def test_categories():
    assert CATEGORIES["general"].label == "Allgemeines Ticket"
    assert CATEGORIES["lead"].label == "Leitungsebene"
    assert CATEGORIES["general"].limit == 5
    assert CATEGORIES["lead"].limit == 5


def test_support_time_boundaries():
    # 2026-11-27 ist ein Freitag.
    assert is_support_time(datetime(2026, 11, 27, 23, 59))        # Fr 23:59
    assert not is_support_time(datetime(2026, 11, 28, 0, 0))      # Sa 00:00
    assert not is_support_time(datetime(2026, 11, 28, 7, 59))     # Sa 07:59
    assert is_support_time(datetime(2026, 11, 28, 8, 0))          # Sa 08:00
    assert not is_support_time(datetime(2026, 11, 23, 15, 59))    # Mo 15:59
    assert is_support_time(datetime(2026, 11, 23, 16, 0))         # Mo 16:00
    assert not is_support_time(datetime(2026, 11, 23, 20, 0))     # Mo 20:00
    assert is_support_time(datetime(2026, 11, 29, 8, 0))          # So 08:00
    assert not is_support_time(datetime(2026, 11, 29, 20, 0))     # So 20:00


def test_support_time_converts_aware_datetimes():
    from datetime import timezone

    # 15:00 UTC = 16:00 Wien (MEZ) am Montag
    assert is_support_time(datetime(2026, 11, 23, 15, 0, tzinfo=timezone.utc))
    assert not is_support_time(datetime(2026, 11, 23, 14, 59, tzinfo=timezone.utc))


def test_support_hours_lines_has_seven_days():
    lines = support_hours_lines()
    assert len(lines) == 7
    assert lines[0] == "Montag: 16:00–20:00 Uhr"
    assert lines[4] == "Freitag: 16:00–00:00 Uhr"
    assert lines[5] == "Samstag: 08:00–00:00 Uhr"
    assert lines[6] == "Sonntag: 08:00–20:00 Uhr"


def test_channel_name_sanitizes():
    assert channel_name_for("Max Müller 😀", 42) == "willkommen-max-mueller"
    assert channel_name_for("Straße", 42) == "willkommen-strasse"
    assert channel_name_for("😀😀", 12345) == "willkommen-12345"
    assert len(channel_name_for("a" * 500, 1)) <= 100


def test_store_roundtrip(tmp_path):
    path = tmp_path / "data" / "tickets.json"
    store = TicketStore(path)
    store.load()
    t1 = {"case_id": "#T-AAAAAAAAAA", "channel_id": 1, "user_id": 10,
          "category": "general", "created_at": "2026-11-27T10:00:00+01:00", "claimed_by": None}
    t2 = {**t1, "case_id": "#T-BBBBBBBBBB", "channel_id": 2, "category": "lead"}
    store.add(t1)
    store.add(t2)
    store.set_roles("general", 555)

    fresh = TicketStore(path)
    fresh.load()
    assert fresh.get_by_channel(1) == t1
    assert fresh.get_by_channel(99) is None
    assert len(fresh.open_tickets()) == 2
    assert [t["channel_id"] for t in fresh.open_tickets("lead")] == [2]
    assert fresh.role_id("general") == 555
    assert fresh.role_id("lead") is None

    fresh.remove(1)
    again = TicketStore(path)
    again.load()
    assert again.get_by_channel(1) is None
    assert [t["channel_id"] for t in again.open_tickets()] == [2]
    assert again.role_id("general") == 555


def test_store_survives_missing_and_corrupt_file(tmp_path):
    missing = TicketStore(tmp_path / "nope" / "tickets.json")
    missing.load()
    assert missing.open_tickets() == []

    bad = tmp_path / "bad.json"
    bad.write_text("{kaputt", encoding="utf-8")
    store = TicketStore(bad)
    store.load()
    assert store.open_tickets() == []
    store.set_roles("general", 1)  # darf nicht crashen, überschreibt die kaputte Datei
    reloaded = TicketStore(bad)
    reloaded.load()
    assert reloaded.role_id("general") == 1


def test_load_percent():
    assert load_percent(0, 5) == 0
    assert load_percent(2, 5) == 40
    assert load_percent(5, 5) == 100


def test_duration_format():
    assert format_duration(54) == "54s"
    assert format_duration(9330) == "2h 35m 30s"


def test_duration_format_edges():
    assert format_duration(0) == "0s"
    assert format_duration(60) == "1m"
    assert format_duration(3600) == "1h"
    assert format_duration(3661) == "1h 1m 1s"
    assert format_duration(-5) == "0s"


def test_waiting_room_name():
    assert waiting_room_name(True) == "🎫︱🟢 Warteraum"
    assert waiting_room_name(False) == "🎫︱🔴 Warteraum"
