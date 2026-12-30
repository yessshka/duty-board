import sqlite3
import sys
import tkinter as tk
import unittest
import uuid
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

import duty
import duty_hub2 as hub
import weekly

TEST_ROOT = PROJECT_DIR / ".test-tmp"
TEST_ROOT.mkdir(exist_ok=True)


class DutyTests(unittest.TestCase):
    def setUp(self):
        self.db = TEST_ROOT / f"{uuid.uuid4().hex}.sqlite"
        self.store = None

    def tearDown(self):
        if self.store is not None:
            try:
                self.store.close()
            except sqlite3.ProgrammingError:
                pass
        for path in TEST_ROOT.glob(self.db.name + "*"):
            path.unlink(missing_ok=True)
        for path in TEST_ROOT.glob("report_week_*.txt"):
            path.unlink(missing_ok=True)

    def test_parse_date_token(self):
        today = date(2026, 12, 24)
        self.assertEqual(
            hub.parse_date_token("Проверить окно @ 2027-01-08", today),
            ("Проверить окно", "2027-01-08"),
        )
        self.assertEqual(
            hub.parse_date_token("Проверить окно @ 08.12", today),
            ("Проверить окно", "2026-12-08"),
        )
        self.assertEqual(
            hub.parse_date_token("Без даты", today), ("Без даты", "2026-12-24")
        )
        with self.assertRaises(ValueError):
            hub.parse_date_token("Задача @ 31.02", today)
        with self.assertRaises(ValueError):
            hub.parse_date_token("@ 08.12", today)

    def test_validate_vacation_dates(self):
        self.assertEqual(
            hub.validate_vacation_dates("24.12.2026", "2027-01-07"),
            ("2026-12-24", "2027-01-07"),
        )
        self.assertEqual(hub.validate_vacation_dates("", ""), ("", ""))
        with self.assertRaises(ValueError):
            hub.validate_vacation_dates("2027-01-08", "2027-01-07")
        with self.assertRaises(ValueError):
            hub.validate_vacation_dates("31.02.2027", "2027-03-01")

    def test_parse_item_input_window_and_reminder(self):
        today = date(2026, 12, 24)
        window = hub.parse_item_input("Плановое окно @ 24.12 15:00-17:00", "focus", today)
        self.assertEqual(window.text, "Плановое окно")
        self.assertEqual(window.window_start_utc, "2026-12-24T12:00:00+00:00")
        self.assertEqual(window.window_end_utc, "2026-12-24T14:00:00+00:00")
        self.assertIsNone(window.remind_at_utc)
        reminder = hub.parse_item_input("Ждём ответ @ 25.12 10:30", "wait", today)
        self.assertEqual(reminder.remind_at_utc, "2026-12-25T07:30:00+00:00")
        self.assertIsNone(reminder.window_start_utc)
        plain = hub.parse_item_input("Просто заметка", "note", today)
        self.assertEqual(plain.since_date, "2026-12-24")
        self.assertIsNone(plain.remind_at_utc)
        with self.assertRaises(ValueError):
            hub.parse_item_input("Неверно @ 24.12 15:00-17:00", "wait", today)
        with self.assertRaises(ValueError):
            hub.parse_item_input("Неверно @ 24.12 25:00", "focus", today)

    def test_reminder_due_status_and_reset_on_reopen(self):
        self.store = hub.Storage(self.db)
        start = "2026-12-24T12:00:00+00:00"
        end = "2026-12-24T14:00:00+00:00"
        item_id = self.store.add_item(
            "focus", "Окно", "2026-12-24", window_start_utc=start, window_end_utc=end
        )
        row = next(row for row in self.store.list_open() if row["id"] == item_id)
        five_before = "2026-12-24T11:55:00+00:00"
        self.assertFalse(hub.reminder_is_due(row, "2026-12-24T11:40:00+00:00"))
        self.assertTrue(hub.reminder_is_due(row, five_before))
        self.assertIn("через 5 мин", hub.schedule_status(row, five_before))
        self.assertEqual(
            hub.reminder_text(row, five_before)[0], "Дежурная доска: скоро окно"
        )
        self.store.mark_notified(item_id, five_before)
        row = next(row for row in self.store.list_open() if row["id"] == item_id)
        self.assertFalse(hub.reminder_is_due(row, five_before))
        self.store.close_item(item_id)
        self.store.reopen_item(item_id)
        row = next(row for row in self.store.list_open() if row["id"] == item_id)
        self.assertIsNone(row["notified_at_utc"])
        self.assertTrue(hub.reminder_is_due(row, five_before))

    def test_add_item_schedule_validation(self):
        self.store = hub.Storage(self.db)
        with self.assertRaises(ValueError):
            self.store.add_item(
                "wait", "Текст", "2026-12-24",
                window_start_utc="2026-12-24T12:00:00+00:00",
            )
        with self.assertRaises(ValueError):
            self.store.add_item(
                "focus", "Текст", "2026-12-24",
                window_start_utc="2026-12-24T14:00:00+00:00",
                window_end_utc="2026-12-24T12:00:00+00:00",
            )

    def test_history_search_by_text_and_kind(self):
        self.store = hub.Storage(self.db)
        first = self.store.add_item("focus", "Резервное копирование", "2026-12-24")
        second = self.store.add_item("wait", "Сообщение от коллеги", "2026-12-24")
        self.store.close_item(first)
        self.store.close_item(second)
        self.assertEqual([row["id"] for row in self.store.list_closed(query="резерв")], [first])
        self.assertEqual([row["id"] for row in self.store.list_closed(query="ответа")], [second])
        self.assertEqual(len(self.store.list_closed(query="")), 2)

    def test_existing_items_schema_gets_closed_at_and_history(self):
        conn = sqlite3.connect(self.db)
        conn.executescript(
            """
            CREATE TABLE items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                text TEXT NOT NULL,
                since_date TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',
                created_at TEXT NOT NULL
            );
            INSERT INTO items (kind, text, since_date, status, created_at)
                VALUES ('focus', 'Старый открытый пункт', '2026-12-24', 'open',
                        '2026-12-24T09:00:00');
            """
        )
        conn.commit()
        conn.close()

        self.store = hub.Storage(self.db)
        columns = {
            row["name"] for row in self.store.conn.execute("PRAGMA table_info(items)")
        }
        self.assertIn("closed_at", columns)
        open_items = self.store.list_open()
        self.assertEqual(len(open_items), 1)
        item_id = open_items[0]["id"]

        self.store.close_item(item_id)
        closed = self.store.list_closed()
        self.assertEqual(len(closed), 1)
        self.assertIsNotNone(closed[0]["closed_at"])
        self.store.reopen_item(item_id)
        self.assertEqual(self.store.list_closed(), [])
        self.assertEqual(len(self.store.list_open()), 1)

    def test_delete_counter_removes_logs(self):
        self.store = hub.Storage(self.db)
        self.store.add_counter("Проверка")
        row = self.store.conn.execute(
            "SELECT id FROM counters WHERE name = 'Проверка'"
        ).fetchone()
        self.store.change_counter(row["id"], 1)
        self.store.delete_counter(row["id"])
        self.assertEqual(
            self.store.conn.execute(
                "SELECT COUNT(*) FROM counter_logs WHERE counter_id = ?", (row["id"],)
            ).fetchone()[0],
            0,
        )

    def test_legacy_import_is_transactional_and_one_time(self):
        legacy = TEST_ROOT / f"{uuid.uuid4().hex}_legacy.sqlite"
        self.addCleanup(legacy.unlink, missing_ok=True)
        conn = sqlite3.connect(legacy)
        conn.executescript(
            """
            CREATE TABLE counters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL
            );
            CREATE TABLE counter_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                counter_id INTEGER NOT NULL,
                delta INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (counter_id) REFERENCES counters(id)
            );
            CREATE TABLE notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            INSERT INTO counters (id, name) VALUES (1, 'Старый счётчик');
            INSERT INTO counters (id, name) VALUES (2, 'Согласование схем');
            INSERT INTO counter_logs (counter_id, delta, created_at)
                VALUES (1, 2, '2026-12-20');
            INSERT INTO counter_logs (counter_id, delta, created_at)
                VALUES (2, 1, '2026-12-21');
            INSERT INTO counter_logs (counter_id, delta, created_at)
                VALUES (999, 7, '2026-12-21');
            INSERT INTO notes (text, created_at)
                VALUES ('Старая заметка', '2026-12-21');
            """
        )
        conn.commit()
        conn.close()

        self.store = hub.Storage(self.db)
        stats = self.store.import_legacy_achievements(legacy)
        self.assertEqual(
            stats, {"counters": 1, "logs": 2, "skipped_logs": 1, "notes": 1}
        )
        self.assertEqual(
            self.store.get_meta("legacy_achievements_imported"), "1"
        )
        self.assertEqual(
            self.store.conn.execute("SELECT COUNT(*) FROM ach_notes").fetchone()[0], 1
        )
        conn = sqlite3.connect(legacy)
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM counter_logs").fetchone()[0], 3
        )
        conn.close()

        with self.store.conn:
            self.store.conn.execute("DELETE FROM counter_logs")
            self.store.conn.execute("DELETE FROM ach_notes")
        with self.assertRaises(ValueError):
            self.store.import_legacy_achievements(legacy)
        self.assertEqual(
            self.store.conn.execute("SELECT COUNT(*) FROM counter_logs").fetchone()[0], 0
        )
        self.assertEqual(
            self.store.conn.execute("SELECT COUNT(*) FROM ach_notes").fetchone()[0], 0
        )

    def test_import_refuses_nonempty_destination(self):
        legacy = TEST_ROOT / f"{uuid.uuid4().hex}_legacy.sqlite"
        self.addCleanup(legacy.unlink, missing_ok=True)
        conn = sqlite3.connect(legacy)
        conn.executescript(
            """
            CREATE TABLE counters (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE counter_logs (counter_id INTEGER, delta INTEGER, created_at TEXT);
            CREATE TABLE notes (text TEXT, created_at TEXT);
            INSERT INTO counters VALUES (1, 'X');
            INSERT INTO counter_logs VALUES (1, 1, '2026-12-24');
            INSERT INTO notes VALUES ('N', '2026-12-24');
            """
        )
        conn.commit()
        conn.close()
        self.store = hub.Storage(self.db)
        self.store.add_ach_note("Уже есть")
        with self.assertRaises(ValueError):
            self.store.import_legacy_achievements(legacy)
        self.assertEqual(
            self.store.conn.execute("SELECT COUNT(*) FROM ach_notes").fetchone()[0], 1
        )

    def test_auto_import_marks_existing_data_to_prevent_resurrection(self):
        legacy = TEST_ROOT / f"{uuid.uuid4().hex}_legacy.sqlite"
        self.addCleanup(legacy.unlink, missing_ok=True)
        conn = sqlite3.connect(legacy)
        conn.executescript(
            """
            CREATE TABLE counters (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE counter_logs (counter_id INTEGER, delta INTEGER, created_at TEXT);
            CREATE TABLE notes (text TEXT, created_at TEXT);
            INSERT INTO counters VALUES (1, 'Старый');
            INSERT INTO counter_logs VALUES (1, 1, '2026-12-24');
            INSERT INTO notes VALUES ('Старая заметка', '2026-12-24');
            """
        )
        conn.commit()
        conn.close()
        self.store = hub.Storage(self.db)
        self.store.add_ach_note("Уже ведётся вручную")
        with mock.patch.object(hub, "LEGACY_ACH_DB_PATHS", (legacy,)):
            self.assertIsNone(hub.auto_import_legacy_achievements(self.store))
            self.assertEqual(
                self.store.get_meta("legacy_achievements_imported"), "1"
            )
            with self.store.conn:
                self.store.conn.execute("DELETE FROM ach_notes")
            self.assertIsNone(hub.auto_import_legacy_achievements(self.store))
        self.assertEqual(
            self.store.conn.execute("SELECT COUNT(*) FROM ach_notes").fetchone()[0], 0
        )

    def test_weekly_snapshot_for_duty_achievements(self):
        self.store = hub.Storage(self.db)
        counter_id = self.store.conn.execute(
            "SELECT id FROM counters ORDER BY id LIMIT 1"
        ).fetchone()[0]
        with self.store.conn:
            for delta, at in [
                (10, "2026-12-17T12:59:59+00:00"),
                (1, "2026-12-17T13:00:00+00:00"),
                (2, "2026-12-24T12:59:59+00:00"),
                (5, "2026-12-24T13:00:00+00:00"),
            ]:
                self.store.conn.execute(
                    "INSERT INTO counter_logs "
                    "(counter_id, delta, created_at, occurred_at_utc) VALUES (?, ?, ?, ?)",
                    (counter_id, delta, "2026-12-24", at),
                )
            for text, at in [
                ("вне", "2026-12-17T12:59:59+00:00"),
                ("внутри1", "2026-12-17T13:00:00+00:00"),
                ("внутри2", "2026-12-24T12:59:59+00:00"),
                ("вне2", "2026-12-24T13:00:00+00:00"),
            ]:
                self.store.conn.execute(
                    "INSERT INTO ach_notes (text, created_at, occurred_at_utc) VALUES (?, ?, ?)",
                    (text, "2026-12-24", at),
                )
        start = weekly.parse_utc("2026-12-17T13:00:00+00:00")
        end = weekly.parse_utc("2026-12-24T13:00:00+00:00")
        result = weekly.finalize_period(
            self.store.conn, TEST_ROOT, start, end, notes_table="ach_notes"
        )
        self.assertIn("Согласование схем: 3", result["report_text"])
        self.assertIn("внутри1", result["report_text"])
        self.assertIn("внутри2", result["report_text"])
        self.assertNotIn("вне2", result["report_text"])

    def test_add_item_validation(self):
        self.store = hub.Storage(self.db)
        with self.assertRaises(ValueError):
            self.store.add_item("unknown", "текст", "2026-12-24")
        with self.assertRaises(ValueError):
            self.store.add_item("focus", "   ", "2026-12-24")
        with self.assertRaises(ValueError):
            self.store.add_item("focus", "текст", "не дата")

    def test_ui_theme_switch_and_information_column_wider_than_handover(self):
        self.store = hub.Storage(self.db)
        self.store.add_item("focus", "Проверить резервный канал", date.today().isoformat())
        try:
            app = hub.App(self.store, TEST_ROOT)
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        app.update_idletasks()
        app.update()
        self.assertEqual(app.theme_name, "dark")
        self.assertGreater(app.left_col.winfo_width(), app.right_col.winfo_width())
        app.quick_var.set("Не потерять при смене темы")
        app.toggle_settings()
        app._set_theme_choice("light")
        app.save_settings()
        for _ in range(4):
            app.update_idletasks()
            app.update()
        self.assertEqual(app.theme_name, "light")
        self.assertEqual(app.palette["bg"], hub.ui_theme.PALETTES["light"]["bg"])
        self.assertEqual(self.store.get_meta("theme"), "light")
        self.assertEqual(app.quick_var.get(), "Не потерять при смене темы")
        self.assertTrue(app.settings_box.winfo_ismapped())
        self.assertEqual(app.right_col.winfo_width(), app.HANDOVER_WIDTH)
        app.on_close()
        self.store = None

    def test_wrapper_uses_single_implementation(self):
        self.assertIs(duty.main, hub.main)

    def test_ui_smoke_and_report_persistence(self):
        self.store = hub.Storage(self.db)
        due_id = self.store.add_item(
            "wait", "Напоминание на старте", date.today().isoformat(),
            remind_at_utc=weekly.iso_utc(weekly.now_utc() - timedelta(hours=1)),
        )
        try:
            with mock.patch.object(hub, "send_notification", return_value=True) as notifier:
                app = hub.App(self.store, TEST_ROOT)
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        app.withdraw()
        self.assertTrue(notifier.called)
        notified = next(row for row in self.store.list_open() if row["id"] == due_id)
        self.assertIsNotNone(notified["notified_at_utc"])
        self.assertEqual(len(list(TEST_ROOT.glob("report_week_*.txt"))), 1)
        original = self.store.get_meta("vacation_from")
        app.vac_from_var.set("01.01.2030")
        app.vac_to_var.set("10.01.2030")
        app.build_report()
        self.assertEqual(self.store.get_meta("vacation_from"), original)

        self.assertTrue(app.persist_handover_fields())
        self.assertEqual(self.store.get_meta("vacation_from"), "2030-01-01")
        self.assertEqual(self.store.get_meta("vacation_to"), "2030-01-10")

        item_id = self.store.add_item("focus", "Проверить окно", date.today().isoformat())
        app.refresh_all()
        self.store.close_item(item_id)
        app.refresh_all()
        app.open_history()
        self.assertIsNotNone(app.history_win)
        self.assertEqual(len(app.history_win.items), 1)
        app.history_win.listbox.selection_set(0)
        app.history_win.reopen_selected()
        self.assertIn(item_id, [row["id"] for row in self.store.list_open()])
        app.on_close()
        self.store = None


if __name__ == "__main__":
    unittest.main()
