import json
import re
from datetime import datetime

import pytest

from tickets_core import (
    CATEGORIES,
    DEFAULT_HOURS,
    TicketStore,
    channel_name_for,
    format_duration,
    hours_from_json,
    hours_to_json,
    hours_to_text,
    is_support_time,
    load_percent,
    new_case_id,
    parse_hours,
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
    assert not is_support_time(datetime(2026, 11, 23, 0, 30))     # Mo 00:30
    assert is_support_time(datetime(2026, 11, 28, 23, 59))        # Sa 23:59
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


def _ticket(channel_id, category="general", user_id=10):
    return {"case_id": f"#T-{channel_id:010d}", "channel_id": channel_id, "user_id": user_id,
            "category": category, "created_at": "2026-11-27T10:00:00+01:00", "claimed_by": None}


def test_remove_many_saves_once(tmp_path, monkeypatch):
    store = TicketStore(tmp_path / "tickets.json")
    for cid in (1, 2, 3):
        store.add(_ticket(cid))
    saves = []
    original = store.save
    monkeypatch.setattr(store, "save", lambda: (saves.append(1), original())[1])

    assert store.remove_many([1, 3, 99]) == 2
    assert len(saves) == 1
    assert store.remove_many([99, 100]) == 0
    assert store.remove_many([]) == 0
    assert len(saves) == 1  # nichts entfernt: kein Schreiben

    fresh = TicketStore(tmp_path / "tickets.json")
    fresh.load()
    assert [t["channel_id"] for t in fresh.open_tickets()] == [2]


def test_set_roles_many_saves_once(tmp_path, monkeypatch):
    store = TicketStore(tmp_path / "tickets.json")
    saves = []
    original = store.save
    monkeypatch.setattr(store, "save", lambda: (saves.append(1), original())[1])

    store.set_roles_many({"general": 5, "lead": 6})
    assert len(saves) == 1
    fresh = TicketStore(tmp_path / "tickets.json")
    fresh.load()
    assert fresh.role_id("general") == 5
    assert fresh.role_id("lead") == 6


def test_load_drops_malformed_tickets(tmp_path):
    good = _ticket(1)
    path = tmp_path / "tickets.json"
    path.write_text(json.dumps({"tickets": [
        good,
        {"case_id": "x"},                                          # ohne channel_id
        {**good, "channel_id": "7"},                               # channel_id kein int
        {**good, "channel_id": True},                              # bool ist kein gültiger int
        {k: v for k, v in good.items() if k != "category"},        # ohne category
        {**good, "category": 3},                                   # category kein str
        {k: v for k, v in good.items() if k != "user_id"},         # ohne user_id
    ], "roles": {}}), encoding="utf-8")
    store = TicketStore(path)
    store.load()
    assert store.open_tickets() == [good]
    assert not path.with_name("tickets.json.corrupt").exists()  # gültige Datei bleibt


def test_load_corrupt_file_is_renamed(tmp_path, capsys):
    path = tmp_path / "tickets.json"
    path.write_text("{kaputt", encoding="utf-8")
    store = TicketStore(path)
    store.load()
    assert store.open_tickets() == []
    assert not path.exists()
    assert (tmp_path / "tickets.json.corrupt").read_text(encoding="utf-8") == "{kaputt"
    assert "tickets.json" in capsys.readouterr().out  # Warnung wurde ausgegeben

    # Nicht-dict-Inhalt wird ebenfalls beiseitegelegt
    path.write_text("[1, 2]", encoding="utf-8")
    again = TicketStore(path)
    again.load()
    assert not path.exists()
    assert (tmp_path / "tickets.json.corrupt").read_text(encoding="utf-8") == "[1, 2]"


# --- Nicht-UTF-8-Datei -------------------------------------------------------
def test_load_non_utf8_file_is_renamed(tmp_path, capsys):
    path = tmp_path / "tickets.json"
    path.write_bytes(b"\xff\xfe\x00")
    store = TicketStore(path)
    store.load()  # darf nicht werfen
    assert store.open_tickets() == []
    assert not path.exists()
    assert (tmp_path / "tickets.json.corrupt").read_bytes() == b"\xff\xfe\x00"
    assert "tickets.json" in capsys.readouterr().out


# --- Supportzeiten mit eigener Tabelle ---------------------------------------
CUSTOM = {
    0: None,
    1: None,
    2: (10 * 60, 12 * 60),  # Mittwoch 10:00-12:00
    3: None,
    4: (0, 1440),            # Freitag ganztägig
    5: None,
    6: (8 * 60 + 30, 1440),
}


def test_default_hours_table_matches_old_behaviour():
    assert DEFAULT_HOURS[0] == (16 * 60, 20 * 60)
    assert DEFAULT_HOURS[4] == (16 * 60, 1440)
    assert support_hours_lines(None) == support_hours_lines()
    # 2026-11-25 ist ein Mittwoch: Standard 16-20
    assert not is_support_time(datetime(2026, 11, 25, 10, 30))
    assert is_support_time(datetime(2026, 11, 25, 16, 0), None)


def test_is_support_time_with_custom_hours():
    assert is_support_time(datetime(2026, 11, 25, 10, 0), CUSTOM)
    assert is_support_time(datetime(2026, 11, 25, 11, 59), CUSTOM)
    assert not is_support_time(datetime(2026, 11, 25, 12, 0), CUSTOM)   # halboffen
    assert not is_support_time(datetime(2026, 11, 25, 16, 30), CUSTOM)  # Standard wäre offen
    assert not is_support_time(datetime(2026, 11, 23, 17, 0), CUSTOM)   # Montag geschlossen
    assert is_support_time(datetime(2026, 11, 27, 0, 0), CUSTOM)        # Freitag ganztägig
    assert is_support_time(datetime(2026, 11, 27, 23, 59), CUSTOM)
    assert is_support_time(datetime(2026, 11, 29, 8, 30), CUSTOM)
    assert not is_support_time(datetime(2026, 11, 29, 8, 29), CUSTOM)


def test_support_hours_lines_with_custom_hours():
    lines = support_hours_lines(CUSTOM)
    assert len(lines) == 7
    assert lines[0] == "Montag: geschlossen"
    assert lines[2] == "Mittwoch: 10:00–12:00 Uhr"
    assert lines[4] == "Freitag: 00:00–00:00 Uhr"
    assert lines[6] == "Sonntag: 08:30–00:00 Uhr"


# --- parse_hours / hours_to_text ---------------------------------------------
FULL = """Montag: 16:00-20:00
Dienstag: 16:00-20:00
Mittwoch: 10:00-12:30
Donnerstag: geschlossen
Freitag: 16:00-00:00
Samstag: -
Sonntag: 08:00-20:00"""


def test_parse_hours_valid():
    hours = parse_hours(FULL)
    assert hours == {
        0: (960, 1200),
        1: (960, 1200),
        2: (600, 750),
        3: None,
        4: (960, 1440),
        5: None,
        6: (480, 1200),
    }


def test_parse_hours_tolerant_input():
    text = """

    mo : 16:00 – 20:00 Uhr
DI:16:00-20:00 uhr
MITTWOCH:   9:05  -  10:00

do: ZU
fr: Geschlossen
Sa: –
So: 08:00-24:00
"""
    hours = parse_hours(text)
    assert hours[0] == (960, 1200)
    assert hours[1] == (960, 1200)
    assert hours[2] == (545, 600)
    assert hours[3] is None
    assert hours[4] is None
    assert hours[5] is None
    assert hours[6] == (480, 1440)  # 24:00 als Ende


def test_parse_hours_midnight_end_and_all_day():
    text = FULL.replace("Montag: 16:00-20:00", "Montag: 00:00-00:00")
    assert parse_hours(text)[0] == (0, 1440)


def test_hours_to_text_roundtrip():
    assert parse_hours(hours_to_text(DEFAULT_HOURS)) == DEFAULT_HOURS
    assert parse_hours(hours_to_text(CUSTOM)) == CUSTOM
    text = hours_to_text(CUSTOM)
    assert text.splitlines()[0] == "Montag: geschlossen"
    assert text.splitlines()[2] == "Mittwoch: 10:00-12:00"
    assert text.splitlines()[4] == "Freitag: 00:00-00:00"
    assert len(text) <= 400


def test_parse_hours_accepts_support_hours_lines_output():
    # Die Anzeige ("16:00–20:00 Uhr") lässt sich wieder einlesen.
    assert parse_hours("\n".join(support_hours_lines(CUSTOM))) == CUSTOM


def _error(text):
    with pytest.raises(ValueError) as info:
        parse_hours(text)
    return str(info.value)


def test_parse_hours_error_invalid_time():
    bad = FULL.replace("Mittwoch: 10:00-12:30", "Mittwoch: 25:00-26:00")
    msg = _error(bad)
    assert msg.startswith("Zeile 3: Ungültige Uhrzeit")
    assert "25:00-26:00" in msg
    assert _error(FULL.replace("10:00-12:30", "10:61-12:00")).startswith("Zeile 3: Ungültige Uhrzeit")
    assert _error(FULL.replace("10:00-12:30", "zehn Uhr")).startswith("Zeile 3: Ungültige Uhrzeit")
    assert _error(FULL.replace("10:00-12:30", "24:00-24:00")).startswith("Zeile 3: Ungültige Uhrzeit")
    assert _error(FULL.replace("10:00-12:30", "10:00")).startswith("Zeile 3: Ungültige Uhrzeit")
    assert _error(FULL.replace("10:00-12:30", "")).startswith("Zeile 3: Ungültige Uhrzeit")


def test_parse_hours_error_end_before_start():
    assert "Ende muss nach dem Start liegen" in _error(FULL.replace("10:00-12:30", "12:00-10:00"))
    assert "Ende muss nach dem Start liegen" in _error(FULL.replace("10:00-12:30", "12:00-12:00"))
    assert _error(FULL.replace("10:00-12:30", "12:00-10:00")).startswith("Zeile 3:")


def test_parse_hours_error_missing_days():
    text = "\n".join(FULL.splitlines()[:5])
    msg = _error(text)
    assert msg.startswith("Es fehlen Tage:")
    assert "Samstag" in msg and "Sonntag" in msg
    assert "Montag" not in msg
    assert _error("").startswith("Es fehlen Tage:")


def test_parse_hours_error_duplicate_day():
    text = FULL + "\nmo: 10:00-11:00"
    msg = _error(text)
    assert "Tag doppelt" in msg and "Montag" in msg
    assert msg.startswith("Zeile 8:")


def test_parse_hours_error_unknown_day_and_format():
    msg = _error(FULL.replace("Samstag", "Samsatg"))
    assert msg.startswith("Zeile 6: Unbekannter Tag")
    assert "Samsatg" in msg
    msg = _error(FULL.replace("Dienstag: 16:00-20:00", "Dienstag 16:00-20:00"))
    assert msg.startswith("Zeile 2: Ungültiges Format")


def test_parse_hours_line_number_counts_blank_lines():
    text = "\n\n" + FULL.replace("Mittwoch: 10:00-12:30", "Mittwoch: 99:00-12:00")
    assert _error(text).startswith("Zeile 5:")


def test_hours_json_roundtrip():
    raw = hours_to_json(CUSTOM)
    assert raw["0"] is None
    assert raw["2"] == [600, 720]
    assert json.loads(json.dumps(raw)) == raw
    assert hours_from_json(json.loads(json.dumps(raw))) == CUSTOM


@pytest.mark.parametrize("raw", [
    None, [], "x", {}, {"0": None},
    {**hours_to_json(CUSTOM), "7": None},
    {**hours_to_json(CUSTOM), "2": [720, 600]},
    {**hours_to_json(CUSTOM), "2": [600]},
    {**hours_to_json(CUSTOM), "2": [600, 1441]},
    {**hours_to_json(CUSTOM), "2": ["a", "b"]},
    {**hours_to_json(CUSTOM), "2": [True, 700]},
    {**hours_to_json(CUSTOM), "x": None},
])
def test_hours_from_json_rejects_malformed(raw):
    assert hours_from_json(raw) is None


# --- Einstellungen im Store --------------------------------------------------
def test_settings_roundtrip(tmp_path):
    path = tmp_path / "tickets.json"
    store = TicketStore(path)
    store.load()
    assert store.get_setting("category_id") is None
    assert store.get_setting("category_id", 7) == 7
    store.set_settings({
        "category_id": 1, "panel_channel_id": 2, "status_channel_id": 3,
        "feedback_channel_id": 4, "waiting_room_id": 5,
        "limit_general": 6, "limit_lead": 50, "hours": CUSTOM,
    })
    store.add(_ticket(9))
    store.set_roles("general", 77)

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["settings"]["category_id"] == 1
    assert data["settings"]["hours"]["2"] == [600, 720]  # JSON: Liste, String-Schlüssel
    assert data["settings"]["hours"]["0"] is None

    fresh = TicketStore(path)
    fresh.load()
    assert fresh.get_setting("panel_channel_id") == 2
    assert fresh.get_setting("waiting_room_id") == 5
    assert fresh.get_setting("limit_lead") == 50
    assert fresh.get_setting("hours") == CUSTOM
    assert fresh.role_id("general") == 77
    assert len(fresh.open_tickets()) == 1


def test_settings_missing_in_old_file(tmp_path):
    path = tmp_path / "tickets.json"
    path.write_text(json.dumps({"tickets": [], "roles": {"general": 5}}), encoding="utf-8")
    store = TicketStore(path)
    store.load()
    assert store.get_setting("category_id") is None
    assert store.get_setting("hours") is None
    assert store.role_id("general") == 5


def test_load_tolerates_malformed_settings(tmp_path):
    path = tmp_path / "tickets.json"
    good_hours = hours_to_json(CUSTOM)
    path.write_text(json.dumps({"tickets": [], "roles": {}, "settings": {
        "category_id": "123",          # kein int
        "panel_channel_id": True,      # bool ist kein int
        "status_channel_id": 3.5,      # float
        "feedback_channel_id": 44,     # gültig
        "waiting_room_id": None,
        "limit_general": 0,            # außerhalb 1..50
        "limit_lead": 51,
        "hours": {"0": [900, 800]},    # ungültig
        "unbekannt": 5,
    }}), encoding="utf-8")
    store = TicketStore(path)
    store.load()
    assert store.get_setting("category_id") is None
    assert store.get_setting("panel_channel_id") is None
    assert store.get_setting("status_channel_id") is None
    assert store.get_setting("feedback_channel_id") == 44
    assert store.get_setting("waiting_room_id") is None
    assert store.get_setting("limit_general") is None
    assert store.get_setting("limit_lead") is None
    assert store.get_setting("hours") is None
    assert store.get_setting("unbekannt") is None
    assert not path.with_name("tickets.json.corrupt").exists()

    for bad in ([1, 2], "x", 5, None):
        path.write_text(json.dumps({"tickets": [], "roles": {}, "settings": bad}), encoding="utf-8")
        again = TicketStore(path)
        again.load()
        assert again.get_setting("feedback_channel_id") is None

    path.write_text(json.dumps({"settings": {"hours": good_hours, "limit_general": 3}}), encoding="utf-8")
    ok = TicketStore(path)
    ok.load()
    assert ok.get_setting("hours") == CUSTOM
    assert ok.get_setting("limit_general") == 3


def test_set_setting_and_set_settings_save_once(tmp_path, monkeypatch):
    store = TicketStore(tmp_path / "tickets.json")
    saves = []
    original = store.save
    monkeypatch.setattr(store, "save", lambda: (saves.append(1), original())[1])

    store.set_setting("category_id", 11)
    assert len(saves) == 1
    store.set_settings({"limit_general": 3, "limit_lead": 4})
    assert len(saves) == 2
    store.set_settings({"hours": CUSTOM, "status_channel_id": 8, "feedback_channel_id": 9})
    assert len(saves) == 3

    fresh = TicketStore(tmp_path / "tickets.json")
    fresh.load()
    assert fresh.get_setting("category_id") == 11
    assert fresh.get_setting("limit_general") == 3
    assert fresh.get_setting("limit_lead") == 4
    assert fresh.get_setting("feedback_channel_id") == 9


def test_clear_setting(tmp_path):
    path = tmp_path / "tickets.json"
    store = TicketStore(path)
    store.set_setting("category_id", 11)
    store.clear_setting("category_id")
    store.clear_setting("category_id")  # schon weg: kein Fehler
    assert store.get_setting("category_id") is None
    fresh = TicketStore(path)
    fresh.load()
    assert fresh.get_setting("category_id") is None


def test_set_setting_rejects_invalid_values(tmp_path):
    path = tmp_path / "tickets.json"
    store = TicketStore(path)
    store.set_setting("limit_general", 4)
    for key, value in [
        ("limit_general", 0), ("limit_general", 51), ("limit_lead", "3"), ("limit_lead", True),
        ("category_id", "1"), ("category_id", True), ("category_id", 1.5),
        ("hours", {0: (10, 5)}), ("hours", "x"), ("hours", {0: None}),
        ("unbekannt", 1),
    ]:
        with pytest.raises(ValueError):
            store.set_setting(key, value)
    # set_settings ist alles-oder-nichts
    with pytest.raises(ValueError):
        store.set_settings({"limit_lead": 9, "limit_general": 99})
    assert store.get_setting("limit_lead") is None
    assert store.get_setting("limit_general") == 4


def test_set_setting_rolls_back_when_save_fails(tmp_path, monkeypatch):
    store = TicketStore(tmp_path / "tickets.json")
    store.set_setting("limit_general", 4)

    def boom():
        raise OSError("voll")

    monkeypatch.setattr(store, "save", boom)
    with pytest.raises(OSError):
        store.set_setting("limit_general", 9)
    with pytest.raises(OSError):
        store.set_settings({"limit_lead": 2, "category_id": 5})
    with pytest.raises(OSError):
        store.clear_setting("limit_general")
    assert store.get_setting("limit_general") == 4
    assert store.get_setting("limit_lead") is None
    assert store.get_setting("category_id") is None


def test_set_setting_tuple_hours_become_lists_in_json(tmp_path):
    path = tmp_path / "tickets.json"
    store = TicketStore(path)
    store.set_setting("hours", DEFAULT_HOURS)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["settings"]["hours"]["0"] == [960, 1200]
    assert store.get_setting("hours") == DEFAULT_HOURS


def test_limit_for_default_and_override(tmp_path):
    store = TicketStore(tmp_path / "tickets.json")
    assert store.limit_for("general") == CATEGORIES["general"].limit == 5
    assert store.limit_for("lead") == 5
    store.set_setting("limit_general", 12)
    assert store.limit_for("general") == 12
    assert store.limit_for("lead") == 5
    store.clear_setting("limit_general")
    assert store.limit_for("general") == 5


def test_non_pair_hours_raise_value_error(tmp_path):
    store = TicketStore(tmp_path / "tickets.json")
    base = dict(CUSTOM)
    for bad in (5, (1,), (1, 2, 3), "ab", 1.5):
        broken = {**base, 2: bad}
        with pytest.raises(ValueError):
            hours_to_json(broken)
        with pytest.raises(ValueError):
            store.set_setting("hours", broken)
    assert store.get_setting("hours") is None
