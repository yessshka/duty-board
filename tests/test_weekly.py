import hashlib
import json
import sqlite3
import sys
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

import maintenance
import weekly

TEST_ROOT = PROJECT_DIR / ".test-tmp"
TEST_ROOT.mkdir(exist_ok=True)
MSK = timezone(timedelta(hours=3))


class WeeklyTests(unittest.TestCase):
    def setUp(self):
        self.db = TEST_ROOT / f"{uuid.uuid4().hex}.sqlite"
        self.conn = None

    def tearDown(self):
        if self.conn is not None:
            self.conn.close()
        for path in TEST_ROOT.glob(self.db.name + "*"):
            path.unlink(missing_ok=True)
        for path in TEST_ROOT.glob("report_week_*.txt"):
            path.unlink(missing_ok=True)

    def test_cutoff_periods_thursday_1600_msk(self):
        before = datetime(2026, 12, 24, 15, 59, tzinfo=MSK)
        start, end = weekly.current_period(before)
        self.assertEqual(weekly.iso_utc(start), "2026-12-17T13:00:00+00:00")
        self.assertEqual(weekly.iso_utc(end), "2026-12-24T13:00:00+00:00")
        self.assertEqual(
            weekly.iso_utc(weekly.last_closed_period(before)[1]),
            "2026-12-17T13:00:00+00:00",
        )

        at_cutoff = datetime(2026, 12, 24, 16, 0, tzinfo=MSK)
        start, end = weekly.current_period(at_cutoff)
        self.assertEqual(weekly.iso_utc(start), "2026-12-24T13:00:00+00:00")
        self.assertEqual(weekly.iso_utc(end), "2026-12-31T13:00:00+00:00")
        self.assertEqual(
            weekly.iso_utc(weekly.last_closed_period(at_cutoff)[1]),
            "2026-12-24T13:00:00+00:00",
        )

        monday = datetime(2026, 12, 21, 12, 0, tzinfo=MSK)
        self.assertEqual(
            weekly.iso_utc(weekly.current_period(monday)[0]),
            "2026-12-17T13:00:00+00:00",
        )

    def test_legacy_date_migrates_to_noon_msk(self):
        conn = sqlite3.connect(self.db)
        conn.executescript(
            """
            CREATE TABLE counters (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE counter_logs (
                id INTEGER PRIMARY KEY, counter_id INTEGER, delta INTEGER,
                created_at TEXT
            );
            CREATE TABLE notes (id INTEGER PRIMARY KEY, text TEXT, created_at TEXT);
            INSERT INTO counters VALUES (1, 'X');
            INSERT INTO counter_logs VALUES (1, 1, 2, '2026-12-24');
            INSERT INTO notes VALUES (1, 'N', '2026-12-24');
            """
        )
        with conn:
            weekly.ensure_schema(conn, notes_table="notes")
        self.assertEqual(
            conn.execute("SELECT occurred_at_utc FROM counter_logs").fetchone()[0],
            "2026-12-24T09:00:00+00:00",
        )
        self.assertEqual(
            conn.execute("SELECT occurred_at_utc FROM notes").fetchone()[0],
            "2026-12-24T09:00:00+00:00",
        )
        conn.close()

    def test_snapshot_is_bounded_idempotent_and_immutable(self):
        self.conn = sqlite3.connect(self.db)
        self.conn.executescript(
            """
            CREATE TABLE counters (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE counter_logs (
                id INTEGER PRIMARY KEY, counter_id INTEGER, delta INTEGER,
                created_at TEXT, occurred_at_utc TEXT
            );
            CREATE TABLE notes (
                id INTEGER PRIMARY KEY, text TEXT, created_at TEXT,
                occurred_at_utc TEXT
            );
            INSERT INTO counters VALUES (1, 'Согласование');
            """
        )
        with self.conn:
            weekly.ensure_schema(self.conn, notes_table="notes")
        rows = [
            (1, 100, "2026-12-17T12:59:59+00:00"),
            (1, 1, "2026-12-17T13:00:00+00:00"),
            (1, 2, "2026-12-24T12:59:59+00:00"),
            (1, 5, "2026-12-24T13:00:00+00:00"),
        ]
        with self.conn:
            self.conn.executemany(
                "INSERT INTO counter_logs (counter_id, delta, created_at, occurred_at_utc) "
                "VALUES (?, ?, '2026-12-24', ?)",
                rows,
            )
            self.conn.executemany(
                "INSERT INTO notes (text, created_at, occurred_at_utc) VALUES (?, '2026-12-24', ?)",
                [
                    ("до", "2026-12-17T12:59:59+00:00"),
                    ("внутри1", "2026-12-17T13:00:00+00:00"),
                    ("внутри2", "2026-12-24T12:59:59+00:00"),
                    ("после", "2026-12-24T13:00:00+00:00"),
                ],
            )
        start = datetime(2026, 12, 17, 16, 0, tzinfo=MSK)
        end = datetime(2026, 12, 24, 16, 0, tzinfo=MSK)
        now = datetime(2026, 12, 24, 16, 0, 5, tzinfo=MSK)
        first = weekly.finalize_period(
            self.conn, TEST_ROOT, start, end, now=now, notes_table="notes"
        )
        self.assertTrue(first["created"])
        self.assertTrue(first["file_path"].is_file())
        self.assertIn("17.12.2026 16:00 — 24.12.2026 16:00 МСК", first["report_text"])
        self.assertIn("Согласование: 3", first["report_text"])
        self.assertIn("внутри1", first["report_text"])
        self.assertIn("внутри2", first["report_text"])
        self.assertNotIn("до\n", first["report_text"])
        self.assertNotIn("после", first["report_text"])
        summary = json.loads(first["summary_json"])
        self.assertEqual(summary["counters"], [{"name": "Согласование", "total": 3}])
        self.assertEqual(len(summary["notes"]), 2)
        self.assertEqual(
            first["sha256"],
            hashlib.sha256(first["report_text"].encode("utf-8")).hexdigest(),
        )

        second = weekly.finalize_period(
            self.conn, TEST_ROOT, start, end, now=now, notes_table="notes"
        )
        self.assertFalse(second["created"])
        self.assertEqual(second["report_text"], first["report_text"])
        self.assertEqual(second["file_path"], first["file_path"])
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM weekly_reports").fetchone()[0], 1
        )

        with self.conn:
            self.conn.execute("DELETE FROM counter_logs")
            self.conn.execute("DELETE FROM notes")
        third = weekly.finalize_period(
            self.conn, TEST_ROOT, start, end, now=now, notes_table="notes"
        )
        self.assertEqual(third["report_text"], first["report_text"])
        self.assertEqual(third["sha256"], first["sha256"])
        self.assertIn("Согласование: 3", first["file_path"].read_text(encoding="utf-8"))

    def test_latest_closed_export_uses_last_cutoff(self):
        self.conn = sqlite3.connect(self.db)
        self.conn.executescript(
            """
            CREATE TABLE counters (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE counter_logs (
                id INTEGER PRIMARY KEY, counter_id INTEGER, delta INTEGER,
                created_at TEXT, occurred_at_utc TEXT
            );
            CREATE TABLE notes (
                id INTEGER PRIMARY KEY, text TEXT, created_at TEXT,
                occurred_at_utc TEXT
            );
            INSERT INTO counters VALUES (1, 'X');
            INSERT INTO counter_logs VALUES
                (1, 1, 1, '2026-12-24', '2026-12-24T13:00:00+00:00'),
                (2, 1, 2, '2026-12-24', '2026-12-24T13:00:01+00:00');
            """
        )
        with self.conn:
            weekly.ensure_schema(self.conn, notes_table="notes")
        now = datetime(2026, 12, 24, 16, 0, 10, tzinfo=MSK)
        result = weekly.latest_closed_export(
            self.conn, TEST_ROOT, now=now, notes_table="notes"
        )
        self.assertTrue(result["created"])
        self.assertEqual(result["period_end_utc"], "2026-12-24T13:00:00+00:00")
        self.assertNotIn("X: ", result["report_text"])
        again = weekly.latest_closed_export(
            self.conn, TEST_ROOT, now=now, notes_table="notes"
        )
        self.assertFalse(again["created"])


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.dir = TEST_ROOT / f"maintenance_{uuid.uuid4().hex}"
        self.dir.mkdir()
        self.db = self.dir / "sample.sqlite"
        conn = sqlite3.connect(self.db)
        conn.execute("CREATE TABLE t (value TEXT)")
        conn.execute("INSERT INTO t VALUES ('one')")
        conn.commit()
        conn.close()

    def tearDown(self):
        for path in sorted(self.dir.rglob("*"), reverse=True):
            if path.is_file():
                path.unlink()
            elif path.is_dir():
                path.rmdir()
        if self.dir.exists():
            self.dir.rmdir()

    def test_daily_sqlite_backup_and_rotation(self):
        now = datetime(2026, 12, 24, 17, 0)
        first = maintenance.backup_sqlite(self.db, now=now)
        self.assertTrue(first.is_file())
        self.assertEqual(first.name, "sample-2026-12-24.sqlite")
        second = maintenance.backup_sqlite(self.db, now=now)
        self.assertEqual(second, first)
        next_day = maintenance.backup_sqlite(
            self.db, now=datetime(2026, 12, 25, 9, 0), keep=1
        )
        self.assertEqual(next_day.name, "sample-2026-12-25.sqlite")
        backups = sorted((self.dir / "backups").iterdir())
        self.assertEqual([path.name for path in backups], ["sample-2026-12-25.sqlite"])
        conn = sqlite3.connect(next_day)
        self.assertEqual(conn.execute("SELECT value FROM t").fetchone()[0], "one")
        conn.close()

    def test_daily_file_backup(self):
        source = self.dir / "state.json"
        source.write_text('{"ok": true}', encoding="utf-8")
        backup = maintenance.backup_file(source, now=datetime(2026, 12, 24))
        self.assertEqual(backup.name, "state-2026-12-24.json")
        self.assertEqual(backup.read_text(encoding="utf-8"), '{"ok": true}')


if __name__ == "__main__":
    unittest.main()
