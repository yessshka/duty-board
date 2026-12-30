import argparse
import datetime as dt
import logging
import os
import re
import shutil
import sys
import sqlite3
import subprocess
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import font as tkfont
from tkinter import ttk

import maintenance
import ui_theme
import weekly

BASE_DIR = Path(__file__).resolve().parent
APP_DIR_NAME = "duty-board"
DB_PATH = BASE_DIR / "duty_handover.sqlite"
OLD_ACH_DB_PATH = BASE_DIR / "achievements.db"
SIBLING_ACH_DB_PATH = BASE_DIR.parent / "achievements" / "achievements.db"
LEGACY_ACH_DB_PATHS = (OLD_ACH_DB_PATH, SIBLING_ACH_DB_PATH)

UI_FONT = "DejaVu Sans"
MONO_FONT = "DejaVu Sans Mono"

DEFAULT_COUNTERS = [
    "Согласование схем",
    "Переключение регионов",
]

KIND_LABELS = {
    "focus": "Фокус / окно",
    "wait": "Ждём ответа",
    "risk": "Риск / контроль",
    "notouch": "Не трогать",
    "note": "Памятка",
}


def default_data_dir() -> Path:
    override = os.environ.get("DUTY_BOARD_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "share"
    return (base / APP_DIR_NAME).resolve()


def _copy_database(source: Path, destination: Path):
    """Копирует базу через SQLite backup API, не изменяя исходный файл."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_path = destination.with_name(destination.name + ".migrating")
    if temp_path.exists():
        temp_path.unlink()
    source_conn = sqlite3.connect(str(source))
    target_conn = sqlite3.connect(str(temp_path))
    try:
        source_conn.backup(target_conn)
    finally:
        target_conn.close()
        source_conn.close()
    try:
        os.replace(temp_path, destination)
    finally:
        if temp_path.exists():
            temp_path.unlink()


def resolve_db_path(data_dir=None, portable: bool = False) -> Path:
    if portable:
        return BASE_DIR / "duty_handover.sqlite"
    target_dir = (
        Path(data_dir).expanduser().resolve() if data_dir else default_data_dir()
    )
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / "duty_handover.sqlite"
    legacy = BASE_DIR / "duty_handover.sqlite"
    if target.resolve() != legacy.resolve() and not target.exists() and legacy.exists():
        _copy_database(legacy, target)
        print(f"Существующая база скопирована в {target}; исходный файл оставлен на месте.")
    return target


def configure_fonts(root: tk.Misc):
    global UI_FONT, MONO_FONT
    installed = set(tkfont.families(root))
    for name in ("Segoe UI", "DejaVu Sans", "Liberation Sans", "Noto Sans"):
        if name in installed:
            UI_FONT = name
            break
    for name in (
        "Consolas",
        "DejaVu Sans Mono",
        "Liberation Mono",
        "Noto Sans Mono",
        "Courier New",
    ):
        if name in installed:
            MONO_FONT = name
            break


def _bind_wraplength(label: ttk.Label, container: tk.Misc, padding: int = 0, minimum: int = 120):
    """Пересчитывает перенос строки по фактической ширине контейнера."""

    def on_configure(event, target=label, extra=padding, minimum_width=minimum):
        width = max(minimum_width, int(event.width) - extra)
        if str(target.cget("wraplength")) != str(width):
            target.configure(wraplength=width)

    container.bind("<Configure>", on_configure, add="+")
    return label


def _format_history_time(value) -> str:
    if not value:
        return "дата закрытия неизвестна"
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError):
        return str(value)


class Storage:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self._init_db()

    def close(self):
        self.conn.close()

    def _init_db(self):
        with self.conn:
            # Таблицы дежурного экрана и передачи дел
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL,
                    text TEXT NOT NULL,
                    since_date TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at TEXT NOT NULL,
                    closed_at TEXT,
                    window_start_utc TEXT,
                    window_end_utc TEXT,
                    remind_at_utc TEXT,
                    notified_at_utc TEXT
                )
                """
            )
            item_columns = {
                row["name"] for row in self.conn.execute("PRAGMA table_info(items)")
            }
            for column in (
                "closed_at",
                "window_start_utc",
                "window_end_utc",
                "remind_at_utc",
                "notified_at_utc",
            ):
                if column not in item_columns:
                    self.conn.execute(f"ALTER TABLE items ADD COLUMN {column} TEXT")
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            defaults = {
                "shift_end": "18:00",
                "playbook": "1. Проверить статусы узлов и свежие логи\n2. Сверить активные туннели и маршруты\n3. Зафиксировать время и симптомы до отката",
                "backup_person": "",
                "vacation_from": dt.date.today().isoformat(),
                "vacation_to": (dt.date.today() + dt.timedelta(days=14)).isoformat(),
            }
            for k, v in defaults.items():
                self.conn.execute(
                    "INSERT OR IGNORE INTO meta(key, value) VALUES (?, ?)", (k, v)
                )

            # Таблицы трекера достижений
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS counters (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT UNIQUE NOT NULL
                )
                """
            )
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS counter_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    counter_id INTEGER NOT NULL,
                    delta INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    occurred_at_utc TEXT NOT NULL,
                    FOREIGN KEY (counter_id) REFERENCES counters(id)
                )
                """
            )
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ach_notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    text TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    occurred_at_utc TEXT NOT NULL
                )
                """
            )
            weekly.ensure_schema(self.conn, notes_table="ach_notes")

            count = self.conn.execute("SELECT COUNT(*) FROM counters").fetchone()[0]
            if count == 0:
                for name in DEFAULT_COUNTERS:
                    self.conn.execute(
                        "INSERT OR IGNORE INTO counters (name) VALUES (?)", (name,)
                    )

    def import_legacy_achievements(self, path: Path) -> dict[str, int]:
        """Одноразово импортирует достижения из старой базы, не меняя её."""
        path = Path(path).expanduser()
        if not path.is_file():
            raise ValueError(f"Файл базы достижений не найден: {path}")
        if self.get_meta("legacy_achievements_imported") == "1":
            raise ValueError("Импорт достижений уже выполнялся для этой базы.")
        logs_cnt = self.conn.execute("SELECT COUNT(*) FROM counter_logs").fetchone()[0]
        notes_cnt = self.conn.execute("SELECT COUNT(*) FROM ach_notes").fetchone()[0]
        if logs_cnt > 0 or notes_cnt > 0:
            raise ValueError(
                "В новой базе уже есть достижения; импорт отменён, чтобы не создать дубли."
            )

        old_conn = sqlite3.connect(str(path))
        old_conn.row_factory = sqlite3.Row
        try:
            old_counters = old_conn.execute("SELECT id, name FROM counters").fetchall()
            old_log_columns = {
                row[1] for row in old_conn.execute("PRAGMA table_info(counter_logs)")
            }
            old_note_columns = {
                row[1] for row in old_conn.execute("PRAGMA table_info(notes)")
            }
            old_log_occurred = (
                "occurred_at_utc" if "occurred_at_utc" in old_log_columns else "NULL"
            )
            old_note_occurred = (
                "occurred_at_utc" if "occurred_at_utc" in old_note_columns else "NULL"
            )
            old_logs = old_conn.execute(
                f"SELECT counter_id, delta, created_at, {old_log_occurred} AS occurred_at_utc "
                "FROM counter_logs"
            ).fetchall()
            old_notes = old_conn.execute(
                f"SELECT text, created_at, {old_note_occurred} AS occurred_at_utc "
                "FROM notes"
            ).fetchall()
        except sqlite3.Error as exc:
            raise ValueError(f"Не удалось прочитать базу достижений: {exc}") from exc
        finally:
            old_conn.close()

        id_map: dict[int, int] = {}
        imported_counters = 0
        imported_logs = 0
        skipped_logs = 0
        imported_notes = 0
        with self.conn:
            for row in old_counters:
                name = (row["name"] or "").strip()
                if not name:
                    continue
                cur = self.conn.execute(
                    "INSERT OR IGNORE INTO counters (name) VALUES (?)", (name,)
                )
                imported_counters += cur.rowcount
                new_row = self.conn.execute(
                    "SELECT id FROM counters WHERE name = ?", (name,)
                ).fetchone()
                if new_row:
                    id_map[row["id"]] = new_row["id"]

            for row in old_logs:
                mapped_id = id_map.get(row["counter_id"])
                if mapped_id is None:
                    # В старой версии могли остаться записи от удалённых счётчиков.
                    skipped_logs += 1
                    continue
                self.conn.execute(
                    "INSERT INTO counter_logs "
                    "(counter_id, delta, created_at, occurred_at_utc) VALUES (?, ?, ?, ?)",
                    (
                        mapped_id,
                        row["delta"],
                        row["created_at"],
                        row["occurred_at_utc"]
                        or weekly.legacy_timestamp_to_utc(row["created_at"]),
                    ),
                )
                imported_logs += 1

            for row in old_notes:
                if (row["text"] or "").strip():
                    self.conn.execute(
                        "INSERT INTO ach_notes "
                        "(text, created_at, occurred_at_utc) VALUES (?, ?, ?)",
                        (
                            row["text"].strip(),
                            row["created_at"],
                            row["occurred_at_utc"]
                            or weekly.legacy_timestamp_to_utc(row["created_at"]),
                        ),
                    )
                    imported_notes += 1
            self.conn.execute(
                "INSERT INTO meta(key, value) VALUES('legacy_achievements_imported', '1') "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
            )
        return {
            "counters": imported_counters,
            "logs": imported_logs,
            "skipped_logs": skipped_logs,
            "notes": imported_notes,
        }

    # --- Дежурный экран и передача дел ---
    def get_meta(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_meta(self, key: str, value: str):
        with self.conn:
            self.conn.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    def set_meta_many(self, values: dict[str, str]):
        with self.conn:
            for key, value in values.items():
                self.conn.execute(
                    "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, value),
                )

    def add_item(
        self,
        kind: str,
        text: str,
        since_date: str,
        window_start_utc: str | None = None,
        window_end_utc: str | None = None,
        remind_at_utc: str | None = None,
    ) -> int:
        if kind not in KIND_LABELS:
            raise ValueError(f"Неизвестный тип пункта: {kind}")
        text = text.strip()
        if not text:
            raise ValueError("Текст пункта не может быть пустым.")
        dt.date.fromisoformat(since_date)
        if window_start_utc:
            window_start_utc = weekly.iso_utc(window_start_utc)
        if window_end_utc:
            window_end_utc = weekly.iso_utc(window_end_utc)
        if remind_at_utc:
            remind_at_utc = weekly.iso_utc(remind_at_utc)
        if window_end_utc and not window_start_utc:
            raise ValueError("Для окончания окна нужно указать его начало.")
        if (
            window_start_utc
            and window_end_utc
            and weekly.parse_utc(window_end_utc) <= weekly.parse_utc(window_start_utc)
        ):
            raise ValueError("Окончание окна должно быть позже начала.")
        if (window_start_utc or window_end_utc) and kind != "focus":
            raise ValueError("Окно со временем можно создать только для типа «Фокус / окно».")
        now = dt.datetime.now().isoformat(timespec="seconds")
        with self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO items(
                    kind, text, since_date, status, created_at,
                    window_start_utc, window_end_utc, remind_at_utc
                ) VALUES(?, ?, ?, 'open', ?, ?, ?, ?)
                """,
                (
                    kind,
                    text,
                    since_date,
                    now,
                    window_start_utc,
                    window_end_utc,
                    remind_at_utc,
                ),
            )
            return int(cur.lastrowid)

    def list_open(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM items WHERE status = 'open' ORDER BY id DESC"
        ).fetchall()

    def close_item(self, item_id: int):
        with self.conn:
            self.conn.execute(
                "UPDATE items SET status = 'done', closed_at = ? WHERE id = ?",
                (dt.datetime.now().isoformat(timespec="seconds"), item_id),
            )

    def reopen_item(self, item_id: int):
        with self.conn:
            self.conn.execute(
                "UPDATE items SET status = 'open', closed_at = NULL, "
                "notified_at_utc = NULL WHERE id = ?",
                (item_id,),
            )

    def mark_notified(self, item_id: int, now=None):
        with self.conn:
            self.conn.execute(
                "UPDATE items SET notified_at_utc = ? WHERE id = ?",
                (weekly.iso_utc(now), item_id),
            )

    def list_closed(self, limit: int = 100, query: str = "") -> list[sqlite3.Row]:
        rows = self.conn.execute(
            """
            SELECT * FROM items
            WHERE status = 'done'
            ORDER BY COALESCE(closed_at, created_at) DESC, id DESC
            """,
        ).fetchall()
        if query:
            needle = query.casefold()
            rows = [
                row
                for row in rows
                if needle in (row["text"] or "").casefold()
                or needle in KIND_LABELS.get(row["kind"], row["kind"]).casefold()
                or needle in (row["closed_at"] or "").casefold()
            ]
        return rows[:limit]

    # --- Достижения ---
    def change_counter(self, counter_id: int, delta: int):
        now = weekly.now_utc()
        with self.conn:
            self.conn.execute(
                "INSERT INTO counter_logs "
                "(counter_id, delta, created_at, occurred_at_utc) VALUES (?, ?, ?, ?)",
                (
                    counter_id,
                    delta,
                    weekly.to_msk(now).date().isoformat(),
                    weekly.iso_utc(now),
                ),
            )

    def add_counter(self, name: str):
        with self.conn:
            self.conn.execute(
                "INSERT OR IGNORE INTO counters (name) VALUES (?)", (name.strip(),)
            )

    def rename_counter(self, counter_id: int, new_name: str):
        with self.conn:
            self.conn.execute(
                "UPDATE counters SET name = ? WHERE id = ?",
                (new_name.strip(), counter_id),
            )

    def delete_counter(self, counter_id: int):
        with self.conn:
            self.conn.execute(
                "DELETE FROM counter_logs WHERE counter_id = ?", (counter_id,)
            )
            self.conn.execute("DELETE FROM counters WHERE id = ?", (counter_id,))

    def add_ach_note(self, text: str):
        now = weekly.now_utc()
        with self.conn:
            self.conn.execute(
                "INSERT INTO ach_notes (text, created_at, occurred_at_utc) VALUES (?, ?, ?)",
                (
                    text.strip(),
                    weekly.to_msk(now).date().isoformat(),
                    weekly.iso_utc(now),
                ),
            )

    def delete_ach_note(self, note_id: int):
        with self.conn:
            self.conn.execute("DELETE FROM ach_notes WHERE id = ?", (note_id,))



def _parse_any_date(token: str, today: dt.date) -> dt.date | None:
    token = token.strip()
    try:
        if "-" in token:
            return dt.date.fromisoformat(token)
        parts = [int(p) for p in token.split(".")]
        if len(parts) == 2:
            day, month = parts
            return dt.date(today.year, month, day)
        if len(parts) == 3:
            day, month, year = parts
            if year < 100:
                year += 2000
            return dt.date(year, month, day)
    except ValueError:
        return None
    return None


def parse_date_token(
    raw: str, today: dt.date | None = None
) -> tuple[str, str]:
    today = today or dt.date.today()
    m = re.search(r"@\s*(\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}(?:\.\d{2,4})?)", raw)
    if not m:
        return raw.strip(), today.isoformat()

    parsed = _parse_any_date(m.group(1), today)
    if parsed is None:
        raise ValueError(
            f"Некорректная дата «{m.group(1)}». Используйте формат ГГГГ-ММ-ДД "
            "или ДД.ММ[.ГГГГ]."
        )

    cleaned = (raw[: m.start()] + raw[m.end() :]).strip(" –-—:")
    if not cleaned:
        raise ValueError("Укажите текст задачи до или после даты.")
    return cleaned, parsed.isoformat()


@dataclass(frozen=True)
class ParsedItemInput:
    text: str
    since_date: str
    window_start_utc: str | None = None
    window_end_utc: str | None = None
    remind_at_utc: str | None = None


def parse_item_input(raw: str, kind: str, today=None) -> ParsedItemInput:
    """Разбирает текст с необязательным суффиксом @ ДАТА [ЧЧ:ММ[-ЧЧ:ММ]]."""
    today = today or weekly.to_msk().date()
    pattern = re.compile(
        r"@\s*(?P<date>\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}(?:\.\d{2,4})?)"
        r"(?:\s+(?P<start>\d{1,2}:\d{2})(?:\s*[-–—]\s*(?P<end>\d{1,2}:\d{2}))?)?"
    )
    match = pattern.search(raw)
    if not match:
        text = raw.strip()
        if not text:
            raise ValueError("Текст пункта не может быть пустым.")
        return ParsedItemInput(text, today.isoformat())

    parsed_date = _parse_any_date(match.group("date"), today)
    if parsed_date is None:
        raise ValueError(
            f"Некорректная дата «{match.group('date')}». Используйте формат "
            "ГГГГ-ММ-ДД или ДД.ММ[.ГГГГ]."
        )
    text = (raw[: match.start()] + raw[match.end() :]).strip(" –-—:")
    if not text:
        raise ValueError("Укажите текст задачи до или после даты.")

    start_token = match.group("start")
    end_token = match.group("end")
    if not start_token:
        return ParsedItemInput(text, parsed_date.isoformat())

    def parse_time(token):
        hour, minute = map(int, token.split(":"))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError(f"Некорректное время «{token}».")
        return dt.time(hour, minute)

    start_time = parse_time(start_token)
    start_dt = dt.datetime.combine(
        parsed_date, start_time, tzinfo=weekly.MOSCOW
    )
    if end_token:
        if kind != "focus":
            raise ValueError(
                "Интервал времени можно указать только для типа «Фокус / окно»."
            )
        end_dt = dt.datetime.combine(
            parsed_date, parse_time(end_token), tzinfo=weekly.MOSCOW
        )
        if end_dt <= start_dt:
            end_dt += dt.timedelta(days=1)
        return ParsedItemInput(
            text,
            parsed_date.isoformat(),
            window_start_utc=weekly.iso_utc(start_dt),
            window_end_utc=weekly.iso_utc(end_dt),
        )
    if kind == "focus":
        return ParsedItemInput(
            text,
            parsed_date.isoformat(),
            window_start_utc=weekly.iso_utc(start_dt),
        )
    return ParsedItemInput(
        text,
        parsed_date.isoformat(),
        remind_at_utc=weekly.iso_utc(start_dt),
    )


def send_notification(title: str, message: str) -> bool:
    binary = shutil.which("notify-send")
    if not binary:
        logging.warning("notify-send не найден; установите libnotify-bin")
        return False
    try:
        result = subprocess.run(
            [binary, "-u", "normal", "--", title, message],
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logging.warning("Не удалось показать уведомление: %s", exc)
        return False
    if result.returncode != 0:
        logging.warning("notify-send завершился с кодом %s", result.returncode)
        return False
    return True


def schedule_status(row, now=None) -> str:
    now = weekly.now_utc(now)
    start_value = row["window_start_utc"]
    if start_value:
        start = weekly.parse_utc(start_value)
        end = weekly.parse_utc(row["window_end_utc"]) if row["window_end_utc"] else None
        if now < start:
            return (
                f"окно {weekly.format_msk(start, '%d.%m %H:%M')} · через "
                f"{weekly.format_countdown((start - now).total_seconds())}"
            )
        if end is not None and now < end:
            return (
                "идёт окно · осталось "
                + weekly.format_countdown((end - now).total_seconds())
            )
        if end is not None:
            return "окно завершено " + weekly.format_msk(end, "%d.%m %H:%M")
        return "контрольная точка " + weekly.format_msk(start, "%d.%m %H:%M")
    remind_value = row["remind_at_utc"]
    if remind_value:
        remind = weekly.parse_utc(remind_value)
        if now < remind:
            return (
                f"напомнить {weekly.format_msk(remind, '%d.%m %H:%M')} · через "
                f"{weekly.format_countdown((remind - now).total_seconds())}"
            )
        return (
            "пора проверить · просрочено "
            + weekly.format_countdown((now - remind).total_seconds())
        )
    return ""


def reminder_is_due(row, now=None) -> bool:
    if row["notified_at_utc"]:
        return False
    now = weekly.now_utc(now)
    if row["window_start_utc"]:
        start = weekly.parse_utc(row["window_start_utc"])
        end = weekly.parse_utc(row["window_end_utc"]) if row["window_end_utc"] else None
        alert_from = start - dt.timedelta(minutes=10)
        stale_after = end if end is not None else start + dt.timedelta(hours=1)
        return alert_from <= now < stale_after
    if row["remind_at_utc"]:
        return now >= weekly.parse_utc(row["remind_at_utc"])
    return False


def reminder_text(row, now=None) -> tuple[str, str]:
    now = weekly.now_utc(now)
    if row["window_start_utc"]:
        start = weekly.parse_utc(row["window_start_utc"])
        if now < start:
            return (
                "Дежурная доска: скоро окно",
                f"Через {weekly.format_countdown((start - now).total_seconds())}: {row['text']}",
            )
        return "Дежурная доска: окно", row["text"]
    return "Дежурная доска: напоминание", row["text"]


def normalize_date_input(value: str, label: str) -> str:
    value = value.strip()
    if not value:
        return ""
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return dt.datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError(
        f"{label}: укажите дату в формате ГГГГ-ММ-ДД или ДД.ММ.ГГГГ."
    )


def validate_vacation_dates(from_value: str, to_value: str) -> tuple[str, str]:
    start = normalize_date_input(from_value, "Начало отпуска")
    end = normalize_date_input(to_value, "Окончание отпуска")
    if start and end and start > end:
        raise ValueError("Дата окончания отпуска не может быть раньше даты начала.")
    return start, end



def days_since(iso_date: str) -> int:
    try:
        d = dt.date.fromisoformat(iso_date)
        return max(0, (dt.date.today() - d).days)
    except ValueError:
        return 0


class ScrollableFrame(tk.Frame):
    """Контейнер с вертикальной прокруткой; полоса видна только при переполнении."""

    def __init__(self, parent, bg: str, *, autohide: bool = True):
        super().__init__(parent, bg=bg, highlightthickness=0, borderwidth=0)
        self._autohide = autohide
        self._scrollbar_shown = False
        self.canvas = tk.Canvas(
            self,
            bg=bg,
            highlightthickness=0,
            borderwidth=0,
            height=80,
            yscrollincrement=20,
        )
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self._on_yview)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.scrollbar.grid(row=0, column=1, sticky="ns", padx=(8, 0))
        if autohide:
            self.scrollbar.grid_remove()
        else:
            self._scrollbar_shown = True
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._window = self.canvas.create_window(
            (0, 0), window=self.inner, anchor="nw"
        )
        self.inner.bind("<Configure>", self._on_inner_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)

    def _on_yview(self, first, last):
        self.scrollbar.set(first, last)
        if not self._autohide:
            return
        needed = not (float(first) <= 0.0 and float(last) >= 1.0)
        if needed != self._scrollbar_shown:
            if needed:
                self.scrollbar.grid()
            else:
                self.scrollbar.grid_remove()
            self._scrollbar_shown = needed

    def _on_inner_configure(self, _event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event):
        self.canvas.itemconfigure(self._window, width=event.width)


def install_mousewheel(root: tk.Misc):
    """Прокручивает ScrollableFrame под указателем (X11 и Windows)."""

    def on_mousewheel(event):
        try:
            widget = root.winfo_containing(event.x_root, event.y_root)
        except (KeyError, TypeError):
            return None
        while widget is not None:
            if isinstance(widget, ScrollableFrame):
                if getattr(event, "num", None) == 4:
                    units = -1
                elif getattr(event, "num", None) == 5:
                    units = 1
                elif getattr(event, "delta", 0):
                    units = -1 if event.delta > 0 else 1
                else:
                    return None
                widget.canvas.yview_scroll(units * 3, "units")
                return "break"
            widget = getattr(widget, "master", None)
        return None

    for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
        root.bind_all(sequence, on_mousewheel, add="+")


class AchievementsWindow(tk.Toplevel):
    def __init__(self, parent: "App"):
        super().__init__(parent)
        self.app = parent
        p = parent.palette
        self.title("Учёт достижений")
        self.geometry("820x680")
        self.minsize(680, 560)
        self.configure(bg=p["bg"])
        self.protocol("WM_DELETE_WINDOW", self.close_win)
        self.note_ids: list[int] = []
        self.status_var = tk.StringVar(value="Готово")

        self._build_ui()
        self.refresh_ui()

    def set_status(self, text: str):
        self.status_var.set(text)

    def close_win(self):
        self.app.ach_win = None
        self.destroy()

    def _build_ui(self):
        p = self.app.palette
        outer = ttk.Frame(self, style="TFrame", padding=(16, 12))
        outer.pack(fill="both", expand=True)

        period_card = ttk.Frame(outer, style="Card.TFrame", padding=(14, 10))
        period_card.pack(fill="x", pady=(0, 10))
        self.period_label = ttk.Label(
            period_card,
            text="",
            style="SurfaceMuted.TLabel",
            justify="left",
            anchor="w",
        )
        self.period_label.pack(fill="x")
        _bind_wraplength(self.period_label, period_card, minimum=260)

        counters_card = ttk.Frame(outer, style="Card.TFrame", padding=(14, 10))
        counters_card.pack(fill="x", pady=(0, 10))
        counters_head = ttk.Frame(counters_card, style="Surface.TFrame")
        counters_head.pack(fill="x")
        ttk.Label(
            counters_head,
            text="Типовые задачи за текущий период",
            style="Heading.TLabel",
        ).pack(side="left")
        ttk.Button(
            counters_head,
            text="+ Добавить счётчик",
            style="Secondary.TButton",
            command=self.add_counter,
        ).pack(side="right")
        self.counters_frame = ttk.Frame(counters_card, style="Surface.TFrame")
        self.counters_frame.pack(fill="x", pady=(8, 0))

        notes_card = ttk.Frame(outer, style="Card.TFrame", padding=(14, 10))
        notes_card.pack(fill="both", expand=True)
        ttk.Label(
            notes_card,
            text="Нетиповые достижения",
            style="Heading.TLabel",
        ).pack(anchor="w", pady=(0, 8))

        note_input_frame = ttk.Frame(notes_card, style="Surface.TFrame")
        note_input_frame.pack(fill="x", pady=(0, 8))
        self.note_entry = ttk.Entry(note_input_frame)
        self.note_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.note_entry.bind("<Return>", lambda _e: self.add_note())
        ttk.Button(
            note_input_frame,
            text="Добавить",
            style="Primary.TButton",
            command=self.add_note,
        ).pack(side="right")

        list_shell = tk.Frame(notes_card, bg=p["border"], highlightthickness=0, borderwidth=0)
        list_shell.pack(fill="both", expand=True, pady=(0, 8))
        list_body = tk.Frame(list_shell, bg=p["field_bg"], highlightthickness=0, borderwidth=0)
        list_body.pack(fill="both", expand=True, padx=1, pady=1)
        self.notes_listbox = tk.Listbox(
            list_body,
            height=7,
            bg=p["field_bg"],
            fg=p["text"],
            selectbackground=p["selection_bg"],
            selectforeground=p["selection_fg"],
            activestyle="none",
            selectborderwidth=0,
            highlightthickness=0,
            relief="flat",
            borderwidth=0,
            exportselection=False,
            font=(UI_FONT, 10),
        )
        self.notes_listbox.pack(side="left", fill="both", expand=True)
        self.notes_scroll = ttk.Scrollbar(
            list_body,
            orient="vertical",
            command=self.notes_listbox.yview,
        )
        self.notes_scroll.pack(side="right", fill="y", padx=(6, 0))
        self.notes_listbox.configure(yscrollcommand=self.notes_scroll.set)
        self.notes_listbox.bind("<<ListboxSelect>>", self._on_notes_select)

        self.delete_note_btn = ttk.Button(
            notes_card,
            text="Удалить выбранную запись",
            style="SmallDanger.TButton",
            command=self.delete_note,
            state="disabled",
        )
        self.delete_note_btn.pack(anchor="w")

        export_frame = ttk.Frame(outer, style="TFrame")
        export_frame.pack(fill="x", pady=(10, 0))
        export_frame.columnconfigure(0, weight=1, uniform="exports")
        export_frame.columnconfigure(1, weight=1, uniform="exports")
        ttk.Button(
            export_frame,
            text="Выгрузить закрытую неделю (.txt)",
            style="Primary.TButton",
            command=lambda: self.export_report("week"),
        ).grid(row=0, column=0, sticky="ew", padx=(0, 5))
        ttk.Button(
            export_frame,
            text="Выгрузить за год (.txt)",
            style="Secondary.TButton",
            command=lambda: self.export_report("year"),
        ).grid(row=0, column=1, sticky="ew", padx=(5, 0))

        self.status_label = ttk.Label(
            outer,
            textvariable=self.status_var,
            style="Muted.TLabel",
            anchor="w",
            justify="left",
        )
        self.status_label.pack(fill="x", pady=(8, 0))
        _bind_wraplength(self.status_label, outer, minimum=260)

    def _on_notes_select(self, _event=None):
        self.delete_note_btn.state(["!disabled"] if self.notes_listbox.curselection() else ["disabled"])

    def refresh_ui(self):
        now = weekly.now_utc()
        start, end = weekly.current_period(now)
        start_iso = weekly.iso_utc(start)
        end_iso = weekly.iso_utc(end)

        for widget in self.counters_frame.winfo_children():
            widget.destroy()

        counters = self.app.store.conn.execute(
            """
            SELECT c.id, c.name, COALESCE(SUM(l.delta), 0) AS total
            FROM counters c
            LEFT JOIN counter_logs l
                ON c.id = l.counter_id
               AND l.occurred_at_utc >= ?
               AND l.occurred_at_utc < ?
            GROUP BY c.id
            ORDER BY c.id
            """,
            (start_iso, end_iso),
        ).fetchall()
        for row in counters:
            cid = row["id"]
            name = row["name"]
            total = row["total"]

            r = ttk.Frame(self.counters_frame, style="Row.TFrame", padding=(10, 6))
            r.pack(fill="x", pady=(0, 6))
            r.columnconfigure(0, weight=1)
            name_label = ttk.Label(
                r,
                text=name,
                style="Row.TLabel",
                anchor="w",
                justify="left",
                wraplength=300,
            )
            name_label.grid(row=0, column=0, sticky="w")
            count_label = ttk.Label(
                r,
                text=str(total),
                style="RowNumber.TLabel",
                width=3,
                anchor="e",
            )
            count_label.grid(row=0, column=1, sticky="e", padx=(8, 12))
            add_button = ttk.Button(
                r,
                text="+1",
                style="Small.TButton",
                command=lambda i=cid: self.change_counter(i, 1),
            )
            add_button.grid(row=0, column=2, padx=(0, 4))
            sub_button = ttk.Button(
                r,
                text="−1",
                style="Small.TButton",
                command=lambda i=cid: self.change_counter(i, -1),
            )
            sub_button.grid(row=0, column=3, padx=(0, 4))
            rename_button = ttk.Button(
                r,
                text="Переименовать",
                style="Small.TButton",
                command=lambda i=cid, n=name: self.rename_counter(i, n),
            )
            rename_button.grid(row=0, column=4, padx=(0, 4))
            delete_button = ttk.Button(
                r,
                text="Удалить",
                style="SmallDanger.TButton",
                command=lambda i=cid, n=name: self.delete_counter(i, n),
            )
            delete_button.grid(row=0, column=5)
            fixed_controls = (
                count_label,
                add_button,
                sub_button,
                rename_button,
                delete_button,
            )

            def fit_name(
                event,
                label=name_label,
                controls=fixed_controls,
                row_frame=r,
            ):
                occupied = sum(control.winfo_reqwidth() for control in controls)
                width = max(140, int(event.width) - occupied - 82)
                if str(label.cget("wraplength")) != str(width):
                    label.configure(wraplength=width)

            r.bind("<Configure>", fit_name)

        self.notes_listbox.delete(0, tk.END)
        self.note_ids = []
        notes = self.app.store.conn.execute(
            """
            SELECT id, occurred_at_utc, text FROM ach_notes
            WHERE occurred_at_utc >= ? AND occurred_at_utc < ?
            ORDER BY id DESC
            """,
            (start_iso, end_iso),
        ).fetchall()
        for row in notes:
            self.note_ids.append(row["id"])
            self.notes_listbox.insert(
                tk.END,
                f"[{weekly.format_msk(row['occurred_at_utc'])}]  {row['text']}",
            )
        self.delete_note_btn.state(["disabled"])
        self._update_period_label()

    def _update_period_label(self):
        now = weekly.now_utc()
        start, end = weekly.current_period(now)
        closed_start, _ = weekly.last_closed_period(now)
        text = (
            f"Текущий период: {weekly.period_label(start, end)}\n"
            f"До закрытия: {weekly.format_countdown(weekly.seconds_until_close(now))}"
        )
        row = self.app.store.conn.execute(
            "SELECT generated_at_utc FROM weekly_reports WHERE period_start_utc = ?",
            (weekly.iso_utc(closed_start),),
        ).fetchone()
        if row is None:
            text += "\nПоследняя закрытая неделя ещё не выгружена"
        else:
            text += f"\nПоследняя закрытая неделя выгружена: {weekly.format_msk(row['generated_at_utc'])}"
        if getattr(self.app, "_auto_error", ""):
            text += f"\nАвтовыгрузка: ошибка — {self.app._auto_error}"
        self.period_label.config(text=text)

    def change_counter(self, counter_id: int, delta: int):
        self.app.store.change_counter(counter_id, delta)
        self.refresh_ui()

    def add_counter(self):
        name = ui_theme.ask_string(
            self,
            "Новый счётчик",
            "Название типовой задачи:",
        )
        if name and name.strip():
            self.app.store.add_counter(name.strip())
            self.refresh_ui()
            self.set_status(f"Добавлен счётчик: {name.strip()}")

    def rename_counter(self, counter_id: int, current_name: str):
        new_name = ui_theme.ask_string(
            self,
            "Переименовать счётчик",
            "Новое название задачи:",
            initialvalue=current_name,
        )
        if not new_name or not new_name.strip() or new_name.strip() == current_name:
            return
        try:
            self.app.store.rename_counter(counter_id, new_name.strip())
            self.refresh_ui()
            self.set_status(f"Счётчик переименован: {new_name.strip()}")
        except sqlite3.IntegrityError:
            ui_theme.show_message(
                self,
                "Счётчик уже существует",
                "Задача с таким названием уже есть в списке. Выберите другое название.",
                kind="warning",
            )

    def delete_counter(self, counter_id: int, name: str):
        confirmed = ui_theme.ask_yes_no(
            self,
            "Удаление счётчика",
            f"Удалить счётчик «{name}» и всю его историю из базы?\nЭто действие нельзя отменить.",
            confirm_text="Удалить",
            destructive=True,
        )
        if not confirmed:
            return
        self.app.store.delete_counter(counter_id)
        self.refresh_ui()
        self.set_status(f"Счётчик удалён: {name}")

    def add_note(self):
        text = self.note_entry.get().strip()
        if not text:
            self.set_status("Введите текст достижения, чтобы добавить запись.")
            return
        self.app.store.add_ach_note(text)
        self.note_entry.delete(0, tk.END)
        self.refresh_ui()
        self.set_status("Нетиповое достижение добавлено.")

    def delete_note(self):
        sel = self.notes_listbox.curselection()
        if not sel:
            return
        if not ui_theme.ask_yes_no(
            self,
            "Удаление записи",
            "Удалить выбранную запись из текущего периода?",
            confirm_text="Удалить",
            destructive=True,
        ):
            return
        nid = self.note_ids[sel[0]]
        self.app.store.delete_ach_note(nid)
        self.refresh_ui()
        self.set_status("Запись удалена.")

    def export_report(self, period: str):
        now = weekly.now_utc()
        if period == "week":
            try:
                result = self.app.export_latest_closed_week()
            except (sqlite3.Error, OSError, ValueError) as exc:
                ui_theme.show_message(
                    self,
                    "Ошибка выгрузки",
                    f"Не удалось сформировать недельный отчёт: {exc}",
                    kind="error",
                )
                return
            report_text = result["report_text"]
            filepath = result["file_path"]
            state_text = (
                "Недельный отчёт сформирован и скопирован в буфер обмена."
                if result["created"]
                else "Использован сохранённый снимок недели; текст скопирован в буфер обмена."
            )
            status_text = f"{state_text} Файл: {filepath}"
        else:
            if period != "year":
                raise ValueError(f"Неизвестный период: {period}")
            year = weekly.to_msk(now).year
            report_text = weekly.year_report_text(
                self.app.store.conn, now=now, notes_table="ach_notes"
            )
            self.app.report_dir.mkdir(parents=True, exist_ok=True)
            filepath = self.app.next_report_path(f"report_year_{year}.txt")
            filepath.write_text(report_text, encoding="utf-8")
            status_text = f"Годовой отчёт сохранён: {filepath}. Текст скопирован в буфер обмена."

        self.app.clipboard_clear()
        self.app.clipboard_append(report_text)
        self.app.update()
        self.refresh_ui()
        self.set_status(status_text)


class BoardWindow(tk.Toplevel):
    def __init__(self, parent: "App"):
        super().__init__(parent)
        self.app = parent
        p = parent.palette
        self.title("Табло смены")
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        width = min(1360, max(1000, sw - 100))
        height = min(860, max(620, sh - 140))
        self.geometry(f"{width}x{height}")
        self.minsize(min(1000, width), min(600, height))
        self.configure(bg=p["bg"])
        self.bind("<Escape>", lambda _e: self.close_board())
        self.bind("<F11>", lambda _e: self.close_board())
        self.protocol("WM_DELETE_WINDOW", self.close_board)
        self._tick_id = None

        top = ttk.Frame(self, style="Card.TFrame", padding=(16, 10))
        top.pack(fill="x", padx=16, pady=(12, 8))

        self.clock_lbl = ttk.Label(
            top,
            text="",
            style="BoardClock.TLabel",
        )
        self.clock_lbl.pack(side="left")

        self.shift_lbl = ttk.Label(
            top,
            text="",
            style="BoardShift.TLabel",
        )
        self.shift_lbl.pack(side="left", padx=(18, 0))

        ttk.Button(
            top,
            text="Закрыть табло (Esc)",
            command=self.close_board,
            style="Secondary.TButton",
        ).pack(side="right")

        self.body = ttk.Frame(self, style="TFrame", padding=(16, 0, 16, 14))
        self.body.pack(fill="both", expand=True)
        for column in (0, 1):
            self.body.columnconfigure(column, weight=1, uniform="board")
        for row in (0, 1):
            self.body.rowconfigure(row, weight=1, uniform="board")

        self.refresh()
        self._tick()

    def close_board(self):
        if self._tick_id is not None:
            try:
                self.after_cancel(self._tick_id)
            except tk.TclError:
                pass
            self._tick_id = None
        self.app.board_win = None
        self.destroy()

    def _make_col(self, parent, title: str, role: str, row: int, column: int) -> tk.Frame:
        p = self.app.palette
        box = ttk.Frame(parent, style="Card.TFrame", padding=(14, 10))
        box.grid(
            row=row,
            column=column,
            sticky="nsew",
            padx=(0, 10) if column == 0 else (0, 0),
            pady=(0, 10) if row == 0 else (0, 0),
        )
        ttk.Label(
            box,
            text=title,
            style=f"{role}.TLabel",
        ).pack(anchor="w", pady=(0, 8))
        scroll = ScrollableFrame(box, bg=p["surface"])
        scroll.pack(fill="both", expand=True)
        return scroll.inner

    def _add_item(
        self,
        parent: tk.Frame,
        title: str,
        detail: str = "",
        *,
        title_style: str = "Board.TLabel",
    ):
        wrapper = ttk.Frame(parent, style="Surface.TFrame")
        wrapper.pack(fill="x", pady=(0, 8))
        title_label = ttk.Label(
            wrapper,
            text=title,
            style=title_style,
            justify="left",
            anchor="w",
            wraplength=360,
        )
        title_label.pack(fill="x")
        _bind_wraplength(title_label, wrapper, minimum=120)
        if detail:
            detail_label = ttk.Label(
                wrapper,
                text=detail,
                style="BoardMuted.TLabel",
                justify="left",
                anchor="w",
                wraplength=360,
            )
            detail_label.pack(fill="x", pady=(1, 0))
            _bind_wraplength(detail_label, wrapper, minimum=120)
        return wrapper

    def refresh(self):
        for widget in self.body.winfo_children():
            widget.destroy()

        c_focus = self._make_col(self.body, "В фокусе и окна", "Focus", 0, 0)
        c_wait = self._make_col(self.body, "Ждём ответа", "Wait", 0, 1)
        c_risk = self._make_col(self.body, "На контроле / риски", "Risk", 1, 0)
        c_safe = self._make_col(self.body, "Не трогать / памятка", "Safe", 1, 1)

        for row in self.app.store.list_open():
            kind = row["kind"]
            text = row["text"]
            status = schedule_status(row)
            if kind == "focus":
                self._add_item(c_focus, f"• {text}", status)
            elif kind == "risk":
                detail = f"с {row['since_date']}"
                if status:
                    detail += f" · {status}"
                self._add_item(c_risk, f"• {text}", detail)
            elif kind == "wait":
                detail = f"{days_since(row['since_date'])} дн. · с {row['since_date']}"
                if status:
                    detail += f" · {status}"
                self._add_item(c_wait, f"• {text}", detail)
            elif kind == "notouch":
                self._add_item(
                    c_safe,
                    f"! {text}",
                    status,
                    title_style="BoardStrong.TLabel",
                )
            elif kind == "note":
                self._add_item(c_safe, f"– {text}", status)

        playbook = self.app.store.get_meta("playbook", "").strip()
        if playbook:
            label = ttk.Label(
                c_safe,
                text=playbook,
                style="BoardMuted.TLabel",
                justify="left",
                anchor="w",
                wraplength=360,
            )
            label.pack(fill="x", pady=(6, 0))
            _bind_wraplength(label, c_safe, padding=4, minimum=120)

    def _tick(self):
        if not self.winfo_exists():
            return
        now = dt.datetime.now()
        self.clock_lbl.config(text=now.strftime("%d.%m.%Y  %H:%M:%S"))
        self.shift_lbl.config(text=self.app.shift_status_text(now))
        self._tick_id = self.after(1000, self._tick)


class HistoryWindow(tk.Toplevel):
    def __init__(self, parent: "App"):
        super().__init__(parent)
        self.app = parent
        p = parent.palette
        self.title("Закрытые дела")
        self.geometry("840x560")
        self.minsize(640, 430)
        self.configure(bg=p["bg"])
        self.bind("<Escape>", lambda _e: self.close_win())
        self.protocol("WM_DELETE_WINDOW", self.close_win)
        self.items: list[sqlite3.Row] = []

        outer = ttk.Frame(self, style="TFrame", padding=(16, 12))
        outer.pack(fill="both", expand=True)
        header = ttk.Frame(outer, style="TFrame")
        header.pack(fill="x", pady=(0, 4))
        ttk.Label(header, text="Закрытые дела", style="Title.TLabel").pack(side="left")
        self.count_label = ttk.Label(header, text="", style="Muted.TLabel")
        self.count_label.pack(side="right")

        description = ttk.Label(
            outer,
            text="Последние 100 закрытых пунктов. Выберите пункт и нажмите «Вернуть выбранное» или дважды щёлкните по строке.",
            style="Muted.TLabel",
            justify="left",
            anchor="w",
        )
        description.pack(fill="x", pady=(0, 10))
        _bind_wraplength(description, outer, minimum=260)

        search_frame = ttk.Frame(outer, style="TFrame")
        search_frame.pack(fill="x", pady=(0, 8))
        ttk.Label(search_frame, text="Поиск", style="Muted.TLabel").pack(
            side="left", padx=(0, 8)
        )
        self.search_var = tk.StringVar()
        self.search_entry = ttk.Entry(search_frame, textvariable=self.search_var)
        self.search_entry.pack(side="left", fill="x", expand=True)

        list_shell = tk.Frame(outer, bg=p["border"], highlightthickness=0, borderwidth=0)
        list_shell.pack(fill="both", expand=True)
        list_body = tk.Frame(list_shell, bg=p["field_bg"], highlightthickness=0, borderwidth=0)
        list_body.pack(fill="both", expand=True, padx=1, pady=1)
        self.listbox = tk.Listbox(
            list_body,
            bg=p["field_bg"],
            fg=p["text"],
            selectbackground=p["selection_bg"],
            selectforeground=p["selection_fg"],
            activestyle="none",
            selectborderwidth=0,
            highlightthickness=0,
            relief="flat",
            borderwidth=0,
            font=(UI_FONT, 10),
            exportselection=False,
        )
        self.listbox.pack(side="left", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(
            list_body, orient="vertical", command=self.listbox.yview
        )
        scrollbar.pack(side="right", fill="y", padx=(6, 0))
        self.listbox.configure(yscrollcommand=scrollbar.set)
        self.listbox.bind("<<ListboxSelect>>", self._on_selection_change)
        self.listbox.bind("<Double-Button-1>", lambda _e: self.reopen_selected())
        self.search_var.trace_add("write", lambda *_: self.refresh())

        buttons = ttk.Frame(outer, style="TFrame")
        buttons.pack(fill="x", pady=(10, 0))
        self.reopen_btn = ttk.Button(
            buttons,
            text="Вернуть выбранное",
            command=self.reopen_selected,
            style="Primary.TButton",
            state="disabled",
        )
        self.reopen_btn.pack(side="left")
        ttk.Button(
            buttons,
            text="Закрыть",
            command=self.close_win,
            style="Secondary.TButton",
        ).pack(side="right")

        self.refresh()
        self.search_entry.focus_set()

    def _on_selection_change(self, _event=None):
        self.reopen_btn.state(
            ["!disabled"] if self.listbox.curselection() else ["disabled"]
        )

    def close_win(self):
        self.app.history_win = None
        self.destroy()

    def refresh(self):
        query = self.search_var.get().strip()
        self.items = self.app.store.list_closed(100, query)
        self.listbox.delete(0, tk.END)
        for row in self.items:
            closed = _format_history_time(row["closed_at"])
            kind = KIND_LABELS.get(row["kind"], row["kind"])
            self.listbox.insert(tk.END, f"{closed}   ·   {kind}   —   {row['text']}")
        self.count_label.config(
            text=("Найдено: " if query else "Показано: ") + str(len(self.items))
        )
        self.reopen_btn.state(["disabled"])

    def reopen_selected(self):
        selection = self.listbox.curselection()
        if not selection:
            return
        row = self.items[selection[0]]
        self.app.store.reopen_item(row["id"])
        self.app.refresh_all()


class App(tk.Tk):
    HANDOVER_WIDTH = 360

    def __init__(self, store: Storage, report_dir: Path | None = None):
        super().__init__()
        self.store = store
        self.report_dir = (
            Path(report_dir) if report_dir is not None else store.path.parent / "reports"
        )
        self.selected_kind = "focus"
        self.last_closed_id: int | None = None
        self.board_win: BoardWindow | None = None
        self.ach_win: AchievementsWindow | None = None
        self.history_win: HistoryWindow | None = None
        self.settings_visible = False
        self._last_periodic_check = None
        self._auto_error = ""
        self.theme_name = ui_theme.normalize_theme(
            self.store.get_meta("theme", ui_theme.DEFAULT_THEME)
        )
        self.palette: dict[str, str] = {}

        configure_fonts(self)
        self.palette = ui_theme.apply_theme(
            self, self.theme_name, UI_FONT, MONO_FONT
        )
        self.title("Дежурный экран и передача дел")
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        width = min(1360, max(1000, sw - 80))
        height = min(940, max(620, sh - 140))
        self.geometry(f"{width}x{height}")
        self.minsize(min(1120, width), min(660, height))
        self.configure(bg=self.palette["bg"])
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        install_mousewheel(self)

        icon_path = BASE_DIR / "duty.png"
        if icon_path.exists():
            try:
                self.iconphoto(True, tk.PhotoImage(file=str(icon_path)))
            except tk.TclError:
                pass

        self.bind("<F11>", lambda _e: self.open_board())

        self._build_ui()
        self.refresh_all()
        self._periodic_tasks()
        self._tick_clock()

    def _build_ui(self):
        p = self.palette
        self.kind_buttons: dict[str, ttk.Button] = {}

        header = ttk.Frame(self, style="Card.TFrame", padding=(16, 10))
        header.pack(fill="x", padx=16, pady=(12, 8))
        header.columnconfigure(0, weight=1)
        self.clock_lbl = ttk.Label(header, text="", style="Clock.TLabel")
        self.clock_lbl.grid(row=0, column=0, sticky="w")
        self.shift_lbl = ttk.Label(header, text="", style="Shift.TLabel")
        self.shift_lbl.grid(row=1, column=0, sticky="w", pady=(2, 0))

        actions = ttk.Frame(header, style="Surface.TFrame")
        actions.grid(row=0, column=1, rowspan=2, sticky="e", padx=(12, 0))
        self.board_btn = ttk.Button(
            actions,
            text="Открыть табло (F11)",
            command=self.open_board,
            style="Primary.TButton",
        )
        self.board_btn.pack(side="left", padx=(0, 8))
        self.history_btn = ttk.Button(
            actions,
            text="Закрытые",
            command=self.open_history,
            style="Secondary.TButton",
        )
        self.history_btn.pack(side="left", padx=(0, 8))
        self.ach_btn = ttk.Button(
            actions,
            text="Достижения",
            command=self.open_achievements,
            style="Secondary.TButton",
        )
        self.ach_btn.pack(side="left", padx=(0, 8))
        self.settings_btn = ttk.Button(
            actions,
            text="Настройки смены",
            command=self.toggle_settings,
            style="Secondary.TButton",
        )
        self.settings_btn.pack(side="left")

        self.settings_box = ttk.Frame(self, style="Card.TFrame", padding=(14, 10))
        self._build_settings_content()

        self.input_card = ttk.Frame(self, style="Card.TFrame", padding=(14, 10))
        self.input_card.pack(fill="x", padx=16, pady=(0, 8))

        kind_row = ttk.Frame(self.input_card, style="Surface.TFrame")
        kind_row.pack(fill="x")
        ttk.Label(kind_row, text="Тип", style="SurfaceMuted.TLabel").pack(
            side="left", padx=(0, 10)
        )
        for kind_key, label in KIND_LABELS.items():
            button = ttk.Button(
                kind_row,
                text=label,
                command=lambda k=kind_key: self.select_kind(k),
                style="Secondary.TButton",
            )
            button.pack(side="left", padx=(0, 6))
            self.kind_buttons[kind_key] = button
        self._refresh_kind_buttons()

        entry_row = ttk.Frame(self.input_card, style="Surface.TFrame")
        entry_row.pack(fill="x", pady=(8, 0))
        self.quick_var = tk.StringVar()
        self.entry = ttk.Entry(entry_row, textvariable=self.quick_var)
        self.entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.entry.bind("<Return>", lambda _e: self.on_add())
        ttk.Button(
            entry_row,
            text="Добавить",
            command=self.on_add,
            style="Primary.TButton",
        ).pack(side="left")
        self.undo_btn = ttk.Button(
            entry_row,
            text="Вернуть последнюю",
            command=self.undo_close,
            style="Secondary.TButton",
            state="disabled",
        )
        self.undo_btn.pack(side="left", padx=(8, 0))

        hint = ttk.Label(
            self.input_card,
            text=(
                "Необязательный срок: @ 08.12 [15:00[-17:30]]. "
                "Интервал доступен только для типа «Фокус / окно»."
            ),
            style="SurfaceMuted.TLabel",
            justify="left",
            anchor="w",
        )
        hint.pack(fill="x", pady=(8, 0))
        _bind_wraplength(hint, self.input_card, minimum=240)

        self.status_var = tk.StringVar(value="Готово")
        status_bar = ttk.Frame(self, style="TFrame", padding=(18, 6, 18, 10))
        status_bar.pack(side="bottom", fill="x")
        self.status_label = ttk.Label(
            status_bar,
            textvariable=self.status_var,
            style="Status.TLabel",
            anchor="w",
            justify="left",
        )
        self.status_label.pack(fill="x")
        _bind_wraplength(self.status_label, status_bar, padding=36, minimum=240)

        body = ttk.Frame(self, style="TFrame", padding=(16, 0, 16, 0))
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=0, minsize=self.HANDOVER_WIDTH)
        body.rowconfigure(0, weight=1)

        self.left_col = ttk.Frame(body, style="TFrame")
        self.left_col.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self.info_scroll = ScrollableFrame(self.left_col, bg=p["bg"])
        self.info_scroll.pack(fill="both", expand=True)
        self.info_inner = self.info_scroll.inner

        self.right_col = tk.Frame(
            body,
            bg=p["bg"],
            width=self.HANDOVER_WIDTH,
            highlightthickness=0,
            borderwidth=0,
        )
        self.right_col.pack_propagate(False)
        self.right_col.grid(row=0, column=1, sticky="nsew")
        self._build_right_handover()

    def set_status(self, text: str):
        if hasattr(self, "status_var"):
            self.status_var.set(text)

    def _build_settings_content(self):
        row = ttk.Frame(self.settings_box, style="Surface.TFrame")
        row.pack(fill="x")
        row.columnconfigure(6, weight=1)

        ttk.Label(
            row, text="Конец смены, ЧЧ:ММ", style="SurfaceMuted.TLabel"
        ).grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.shift_end_var = tk.StringVar(value=self.store.get_meta("shift_end", "18:00"))
        ttk.Entry(row, textvariable=self.shift_end_var, width=7).grid(
            row=0, column=1, sticky="w", padx=(0, 18)
        )

        ttk.Label(row, text="Тема", style="SurfaceMuted.TLabel").grid(
            row=0, column=2, sticky="w", padx=(0, 6)
        )
        self.theme_var = tk.StringVar(value=self.theme_name)
        self.theme_buttons: dict[str, ttk.Button] = {}
        for column, value, label in (
            (3, "dark", "Тёмная"),
            (4, "light", "Светлая"),
        ):
            button = ttk.Button(
                row,
                text=label,
                command=lambda selected=value: self._set_theme_choice(selected),
                style="Selected.TButton" if value == self.theme_name else "Secondary.TButton",
            )
            button.grid(
                row=0,
                column=column,
                sticky="w",
                padx=(0, 10 if value == "dark" else 18),
            )
            self.theme_buttons[value] = button

        ttk.Label(row, text="Памятка при сбое", style="SurfaceMuted.TLabel").grid(
            row=0, column=5, sticky="w", padx=(0, 6)
        )
        self.playbook_var = tk.StringVar(
            value=self.store.get_meta("playbook", "").replace("\n", " | ")
        )
        ttk.Entry(row, textvariable=self.playbook_var).grid(
            row=0, column=6, sticky="ew", padx=(0, 12)
        )
        ttk.Button(
            row,
            text="Сохранить",
            command=self.save_settings,
            style="Primary.TButton",
        ).grid(row=0, column=7, sticky="e")

    def _set_theme_choice(self, value: str):
        value = ui_theme.normalize_theme(value, self.theme_name)
        self.theme_var.set(value)
        for theme, button in self.theme_buttons.items():
            button.configure(
                style="Selected.TButton" if theme == value else "Secondary.TButton"
            )

    def toggle_settings(self):
        if self.settings_visible:
            self.settings_box.pack_forget()
            self.settings_visible = False
        else:
            self.settings_box.pack(
                fill="x",
                padx=16,
                pady=(0, 8),
                before=self.input_card,
            )
            self.settings_visible = True
        self.settings_btn.configure(
            style="Selected.TButton" if self.settings_visible else "Secondary.TButton"
        )

    def save_settings(self):
        end_str = self.shift_end_var.get().strip()
        try:
            dt.time.fromisoformat(end_str)
        except ValueError:
            ui_theme.show_message(
                self,
                "Формат времени",
                "Укажите время в формате ЧЧ:ММ, например 18:00.",
                kind="warning",
            )
            return
        theme = ui_theme.normalize_theme(self.theme_var.get(), self.theme_name)
        theme_changed = theme != self.theme_name
        self.store.set_meta("shift_end", end_str)
        pb = self.playbook_var.get().strip().replace(" | ", "\n")
        self.store.set_meta("playbook", pb)
        self.store.set_meta("theme", theme)
        self.refresh_all()
        self.set_status("Настройки сохранены.")
        if theme_changed:
            self.after_idle(lambda next_theme=theme: self._apply_theme_live(next_theme))

    def _capture_ui_state(self) -> dict:
        return {
            "quick": self.quick_var.get(),
            "status": self.status_var.get(),
            "settings_visible": self.settings_visible,
            "shift_end": self.shift_end_var.get(),
            "playbook": self.playbook_var.get(),
            "mode": self.mode_var.get(),
            "vac_from": self.vac_from_var.get(),
            "vac_to": self.vac_to_var.get(),
            "backup": self.backup_var.get(),
            "undo_enabled": self.last_closed_id is not None,
            "board_open": bool(
                self.board_win is not None and self.board_win.winfo_exists()
            ),
            "ach_open": bool(
                self.ach_win is not None and self.ach_win.winfo_exists()
            ),
            "ach_note": (
                self.ach_win.note_entry.get()
                if self.ach_win is not None and self.ach_win.winfo_exists()
                else ""
            ),
            "history_open": bool(
                self.history_win is not None and self.history_win.winfo_exists()
            ),
            "history_query": (
                self.history_win.search_var.get()
                if self.history_win is not None and self.history_win.winfo_exists()
                else ""
            ),
        }

    def _apply_theme_live(self, name: str):
        name = ui_theme.normalize_theme(name, self.theme_name)
        if name == self.theme_name:
            return
        state = self._capture_ui_state()
        if self.board_win is not None and self.board_win.winfo_exists():
            self.board_win.close_board()
        if self.ach_win is not None and self.ach_win.winfo_exists():
            self.ach_win.close_win()
        if self.history_win is not None and self.history_win.winfo_exists():
            self.history_win.close_win()

        self.theme_name = name
        self.palette = ui_theme.apply_theme(
            self, self.theme_name, UI_FONT, MONO_FONT
        )
        self.configure(bg=self.palette["bg"])
        for child in self.winfo_children():
            child.destroy()
        self.settings_visible = False
        self._build_ui()

        self.quick_var.set(state["quick"])
        self.shift_end_var.set(state["shift_end"])
        self.playbook_var.set(state["playbook"])
        self.theme_var.set(self.theme_name)
        self.mode_var.set(state["mode"])
        self.vac_from_var.set(state["vac_from"])
        self.vac_to_var.set(state["vac_to"])
        self.backup_var.set(state["backup"])
        self._sync_mode_fields()
        self.status_var.set(state["status"])
        if state["undo_enabled"]:
            self.undo_btn.state(["!disabled"])
        if state["settings_visible"]:
            self.toggle_settings()
        self.refresh_all()

        if state["board_open"]:
            self.open_board()
        if state["ach_open"]:
            self.open_achievements()
            if state["ach_note"] and self.ach_win is not None:
                self.ach_win.note_entry.insert(0, state["ach_note"])
        if state["history_open"]:
            self.open_history()
            if state["history_query"] and self.history_win is not None:
                self.history_win.search_var.set(state["history_query"])

    def _build_right_handover(self):
        p = self.palette
        panel = ttk.Frame(self.right_col, style="Card.TFrame", padding=(14, 12))
        panel.pack(fill="both", expand=True)

        ttk.Label(
            panel,
            text="Передача дел / отпуск",
            style="Heading.TLabel",
        ).pack(anchor="w", pady=(0, 8))

        self.mode_var = tk.StringVar(value="shift")
        mode_row = ttk.Frame(panel, style="Surface.TFrame")
        mode_row.pack(fill="x", pady=(0, 8))
        self.mode_buttons: dict[str, ttk.Button] = {}
        for value, text in (
            ("shift", "Передача смены"),
            ("vacation", "Ухожу в отпуск"),
        ):
            button = ttk.Button(
                mode_row,
                text=text,
                command=lambda selected=value: self._set_mode(selected),
                style="Secondary.TButton",
            )
            button.pack(side="left", padx=(0, 8 if value == "shift" else 0))
            self.mode_buttons[value] = button

        fields = ttk.Frame(panel, style="Surface.TFrame")
        fields.pack(fill="x", pady=(0, 10))
        dates = ttk.Frame(fields, style="Surface.TFrame")
        dates.pack(fill="x", pady=(0, 6))
        dates.columnconfigure(1, weight=1)
        dates.columnconfigure(3, weight=1)
        ttk.Label(dates, text="С", style="SurfaceMuted.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 6)
        )
        self.vac_from_var = tk.StringVar(value=self.store.get_meta("vacation_from"))
        self.vac_from_entry = ttk.Entry(
            dates, textvariable=self.vac_from_var, width=10
        )
        self.vac_from_entry.grid(row=0, column=1, sticky="ew")
        ttk.Label(dates, text="По", style="SurfaceMuted.TLabel").grid(
            row=0, column=2, sticky="w", padx=(10, 6)
        )
        self.vac_to_var = tk.StringVar(value=self.store.get_meta("vacation_to"))
        self.vac_to_entry = ttk.Entry(dates, textvariable=self.vac_to_var, width=10)
        self.vac_to_entry.grid(row=0, column=3, sticky="ew")

        self.backup_label = ttk.Label(
            fields, text="Кто заменяет", style="SurfaceMuted.TLabel"
        )
        self.backup_label.pack(anchor="w", pady=(0, 2))
        self.backup_var = tk.StringVar(value=self.store.get_meta("backup_person"))
        self.backup_entry = ttk.Entry(fields, textvariable=self.backup_var)
        self.backup_entry.pack(fill="x")

        act_row = ttk.Frame(panel, style="Surface.TFrame")
        act_row.pack(fill="x")
        act_row.columnconfigure(0, weight=1, uniform="handover-buttons")
        act_row.columnconfigure(1, weight=1, uniform="handover-buttons")
        ttk.Button(
            act_row,
            text="Копировать",
            command=self.copy_report,
            style="Primary.TButton",
        ).grid(row=0, column=0, sticky="ew", padx=(0, 4))
        ttk.Button(
            act_row,
            text="Сохранить .md",
            command=self.save_report,
            style="Secondary.TButton",
        ).grid(row=0, column=1, sticky="ew", padx=(4, 0))
        ttk.Button(
            act_row,
            text="Сохранить реквизиты",
            command=self.on_save_handover_fields,
            style="Secondary.TButton",
        ).grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))

        ttk.Label(
            panel, text="Предпросмотр отчёта", style="SurfaceMuted.TLabel"
        ).pack(anchor="w", pady=(12, 4))
        report_shell = tk.Frame(
            panel, bg=p["border"], highlightthickness=0, borderwidth=0
        )
        report_shell.pack(fill="both", expand=True)
        report_body = tk.Frame(
            report_shell, bg=p["field_bg"], highlightthickness=0, borderwidth=0
        )
        report_body.pack(fill="both", expand=True, padx=1, pady=1)
        self.report_txt = tk.Text(
            report_body,
            bg=p["field_bg"],
            fg=p["text"],
            insertbackground=p["text"],
            selectbackground=p["selection_bg"],
            selectforeground=p["selection_fg"],
            highlightthickness=0,
            relief="flat",
            borderwidth=0,
            font=(MONO_FONT, 9),
            padx=10,
            pady=8,
            wrap="word",
        )
        self.report_txt.pack(side="left", fill="both", expand=True)
        self.report_scroll = ttk.Scrollbar(
            report_body, orient="vertical", command=self.report_txt.yview
        )
        self.report_scroll.pack(side="right", fill="y", padx=(6, 0))
        self.report_txt.configure(yscrollcommand=self.report_scroll.set)
        for variable in (self.vac_from_var, self.vac_to_var, self.backup_var):
            variable.trace_add("write", lambda *_: self.build_report())
        self._sync_mode_fields()

    def _set_mode(self, value: str):
        self.mode_var.set(value)
        self._on_mode_change()

    def _on_mode_change(self):
        self._sync_mode_fields()
        self.build_report()

    def _sync_mode_fields(self):
        vacation = self.mode_var.get() == "vacation"
        if hasattr(self, "mode_buttons"):
            for value, button in self.mode_buttons.items():
                button.configure(
                    style="Selected.TButton"
                    if value == self.mode_var.get()
                    else "Secondary.TButton"
                )
        new_state = ["!disabled"] if vacation else ["disabled"]
        self.vac_from_entry.state(new_state)
        self.vac_to_entry.state(new_state)
        self.backup_label.configure(text="Кто заменяет" if vacation else "Сменщик")

    def on_save_handover_fields(self):
        if self.persist_handover_fields():
            self.set_status("Реквизиты передачи сохранены.")

    def select_kind(self, kind: str):
        self.selected_kind = kind
        self._refresh_kind_buttons()
        self.entry.focus_set()

    def _refresh_kind_buttons(self):
        for kind, button in self.kind_buttons.items():
            button.configure(
                style="Selected.TButton" if kind == self.selected_kind else "Secondary.TButton"
            )

    def on_add(self):
        raw = self.quick_var.get().strip()
        if not raw:
            return
        try:
            parsed = parse_item_input(raw, self.selected_kind)
            self.store.add_item(
                self.selected_kind,
                parsed.text,
                parsed.since_date,
                window_start_utc=parsed.window_start_utc,
                window_end_utc=parsed.window_end_utc,
                remind_at_utc=parsed.remind_at_utc,
            )
        except ValueError as exc:
            ui_theme.show_message(
                self, "Проверьте задачу", str(exc), kind="warning"
            )
            return
        self.quick_var.set("")
        self.refresh_all()
        self.set_status(f"Добавлена задача: {parsed.text}")

    def on_close_item(self, item_id: int):
        self.store.close_item(item_id)
        self.last_closed_id = item_id
        self.undo_btn.state(["!disabled"])
        self.refresh_all()
        self.set_status("Пункт закрыт. Его можно вернуть кнопкой «Вернуть последнюю».")

    def undo_close(self):
        if self.last_closed_id is not None:
            self.store.reopen_item(self.last_closed_id)
            self.last_closed_id = None
            self.undo_btn.state(["disabled"])
            self.refresh_all()
            self.set_status("Пункт возвращён в работу.")

    def _make_section(self, title: str, role: str, count: int) -> ttk.Frame:
        card = ttk.Frame(self.info_inner, style="Card.TFrame", padding=(14, 6))
        card.pack(fill="x", pady=(0, 6), padx=(0, 4))
        head = ttk.Frame(card, style="Surface.TFrame")
        head.pack(fill="x", pady=(0, 4))
        ttk.Label(head, text=title, style=f"{role}.TLabel").pack(side="left")
        ttk.Label(head, text=str(count), style="SurfaceMuted.TLabel").pack(side="right")
        body = ttk.Frame(card, style="Surface.TFrame")
        body.pack(fill="x")
        return body

    def _render_row(self, parent: ttk.Frame, row: sqlite3.Row, extra: str = ""):
        r = ttk.Frame(parent, style="Row.TFrame", padding=(10, 3))
        r.pack(fill="x", pady=(0, 3))
        content = ttk.Frame(r, style="Row.TFrame")
        done = ttk.Button(
            r,
            text="Готово",
            style="Done.TButton",
            command=lambda iid=row["id"]: self.on_close_item(iid),
        )
        done.pack(side="right", anchor="n", padx=(10, 0))
        content.pack(side="left", fill="x", expand=True)

        title_style = "RowStrong.TLabel" if row["kind"] == "notouch" else "Row.TLabel"
        title_label = ttk.Label(
            content,
            text=row["text"],
            style=title_style,
            anchor="w",
            justify="left",
            wraplength=500,
        )
        title_label.pack(fill="x")

        parts = []
        if extra:
            parts.append(extra)
        schedule = schedule_status(row)
        if schedule:
            parts.append(schedule)
        meta_label = None
        if parts:
            meta_style = "RowMeta.TLabel"
            if row["kind"] == "notouch":
                meta_style = "RowSuccess.TLabel"
            if schedule and ("просрочено" in schedule or "завершено" in schedule):
                meta_style = "RowWarning.TLabel"
            meta_label = ttk.Label(
                content,
                text="  ·  ".join(parts),
                style=meta_style,
                anchor="w",
                justify="left",
                wraplength=500,
            )
            meta_label.pack(fill="x", pady=(1, 0))

        def resize_labels(_event=None, frame=r, button=done, title_lbl=title_label, meta_lbl=meta_label):
            width = max(160, frame.winfo_width() - button.winfo_reqwidth() - 50)
            for label_widget in (title_lbl, meta_lbl):
                if label_widget is not None and str(label_widget.cget("wraplength")) != str(width):
                    label_widget.configure(wraplength=width)

        r.bind("<Configure>", resize_labels)
        return r

    def refresh_all(self):
        for widget in self.info_inner.winfo_children():
            widget.destroy()

        rows = self.store.list_open()
        groups: dict[str, list[sqlite3.Row]] = {
            "focus": [],
            "wait": [],
            "risk": [],
            "safe": [],
        }
        for row in rows:
            if row["kind"] in ("focus", "wait", "risk"):
                groups[row["kind"]].append(row)
            else:
                groups["safe"].append(row)

        sections = (
            ("focus", "В фокусе и окна", "Focus"),
            ("wait", "Ждём ответа", "Wait"),
            ("risk", "На контроле / риски", "Risk"),
            ("safe", "Не трогать / памятка", "Safe"),
        )
        body_by_kind: dict[str, ttk.Frame] = {}
        for kind, title, role in sections:
            body = self._make_section(title, role, len(groups[kind]))
            body_by_kind[kind] = body
            if not groups[kind]:
                ttk.Label(
                    body,
                    text="Открытых пунктов нет",
                    style="SurfaceMuted.TLabel",
                ).pack(anchor="w")

        for row in groups["focus"]:
            self._render_row(body_by_kind["focus"], row)
        for row in groups["wait"]:
            extra = f"{days_since(row['since_date'])} дн. · с {row['since_date']}"
            self._render_row(body_by_kind["wait"], row, extra)
        for row in groups["risk"]:
            self._render_row(body_by_kind["risk"], row, f"с {row['since_date']}")
        for row in groups["safe"]:
            extra = "НЕ ТРОГАТЬ" if row["kind"] == "notouch" else ""
            self._render_row(body_by_kind["safe"], row, extra)

        playbook = self.store.get_meta("playbook", "").strip()
        if playbook:
            safe_body = body_by_kind["safe"]
            if groups["safe"]:
                ttk.Separator(safe_body, orient="horizontal").pack(
                    fill="x", pady=(2, 8)
                )
            playbook_label = ttk.Label(
                safe_body,
                text=playbook,
                style="SurfaceMuted.TLabel",
                justify="left",
                anchor="w",
                wraplength=600,
            )
            playbook_label.pack(fill="x", pady=(0, 2))
            _bind_wraplength(playbook_label, safe_body, minimum=200)

        self.build_report()
        if self.board_win is not None and self.board_win.winfo_exists():
            self.board_win.refresh()
        if self.history_win is not None and self.history_win.winfo_exists():
            self.history_win.refresh()


    def build_report(self):
        items = self.store.list_open()
        focus = [r["text"] for r in items if r["kind"] == "focus"]
        waits = [
            f"{r['text']} (ждём {days_since(r['since_date'])} дн., с {r['since_date']})"
            for r in items
            if r["kind"] == "wait"
        ]
        risks = [f"{r['text']} (с {r['since_date']})" for r in items if r["kind"] == "risk"]
        notouch = [r["text"] for r in items if r["kind"] == "notouch"]
        notes = [r["text"] for r in items if r["kind"] == "note"]

        who = self.backup_var.get().strip()
        if self.mode_var.get() == "vacation":
            v_from = self.vac_from_var.get().strip() or "..."
            v_to = self.vac_to_var.get().strip() or "..."
            header = [
                f"# Передача дел на отпуск ({v_from} – {v_to})",
                f"Дата: {dt.date.today().isoformat()}",
                f"Заменяет: {who or 'не указан'}",
            ]
        else:
            header = [
                "# Передача смены",
                f"Дата: {dt.date.today().isoformat()}",
            ]
            if who:
                header.append(f"Сменщик: {who}")

        lines = [
            *header,
            "",
            "## В работе / окна",
            *(f"- {x}" for x in (focus or ["нет открытых пунктов"])),
            "",
            "## Ждём ответа",
            *(f"- {x}" for x in (waits or ["зависаний нет"])),
            "",
            "## На контроле / риски",
            *(f"- {x}" for x in (risks or ["рисков не отмечено"])),
            "",
            "## Не трогать / пометки",
            *(f"- [не трогать] {x}" for x in notouch),
            *(f"- {x}" for x in notes),
            *([f"- [не трогать] ничего не отмечено"] if not notouch and not notes else []),
        ]
        self.report_txt.delete("1.0", "end")
        self.report_txt.insert("1.0", "\n".join(lines))

    def persist_handover_fields(self):
        try:
            v_from, v_to = validate_vacation_dates(
                self.vac_from_var.get(), self.vac_to_var.get()
            )
        except ValueError as exc:
            ui_theme.show_message(
                self,
                "Проверьте даты отпуска",
                str(exc),
                kind="warning",
            )
            return False
        self.vac_from_var.set(v_from)
        self.vac_to_var.set(v_to)
        self.store.set_meta_many(
            {
                "vacation_from": v_from,
                "vacation_to": v_to,
                "backup_person": self.backup_var.get().strip(),
            }
        )
        self.build_report()
        return True

    def next_report_path(self, filename: str) -> Path:
        path = self.report_dir / filename
        if not path.exists():
            return path
        for suffix in range(1, 10000):
            candidate = path.with_name(f"{path.stem}_{suffix}{path.suffix}")
            if not candidate.exists():
                return candidate
        raise FileExistsError(f"Не удалось подобрать свободное имя для {path}")

    def copy_report(self):
        if not self.persist_handover_fields():
            return
        text = self.report_txt.get("1.0", "end").strip()
        self.clipboard_clear()
        self.clipboard_append(text)
        self.set_status("Отчёт скопирован в буфер обмена.")

    def save_report(self):
        if not self.persist_handover_fields():
            return
        prefix = "vacation" if self.mode_var.get() == "vacation" else "shift"
        self.report_dir.mkdir(parents=True, exist_ok=True)
        out = self.next_report_path(f"{prefix}_{dt.date.today().isoformat()}.md")
        out.write_text(self.report_txt.get("1.0", "end").strip() + "\n", encoding="utf-8")
        self.set_status(f"Отчёт сохранён: {out}")

    def open_board(self):
        if self.board_win is not None and self.board_win.winfo_exists():
            self.board_win.focus_set()
            return
        self.board_win = BoardWindow(self)

    def open_achievements(self):
        if self.ach_win is not None and self.ach_win.winfo_exists():
            self.ach_win.focus_set()
            return
        self.ach_win = AchievementsWindow(self)

    def open_history(self):
        if self.history_win is not None and self.history_win.winfo_exists():
            self.history_win.focus_set()
            return
        self.history_win = HistoryWindow(self)

    def export_latest_closed_week(self):
        return weekly.latest_closed_export(
            self.store.conn, self.report_dir, notes_table="ach_notes"
        )

    def check_due_reminders(self, now=None):
        now = weekly.now_utc(now)
        changed = False
        for row in self.store.list_open():
            if not reminder_is_due(row, now):
                continue
            title, message = reminder_text(row, now)
            send_notification(title, message)
            self.store.mark_notified(row["id"], now)
            changed = True
        return changed

    def _auto_export_closed_week(self):
        try:
            result = self.export_latest_closed_week()
            self._auto_error = ""
            if (
                result["created"]
                and self.ach_win is not None
                and self.ach_win.winfo_exists()
            ):
                self.ach_win.refresh_ui()
            return result
        except (sqlite3.Error, OSError, ValueError) as exc:
            self._auto_error = str(exc)
            logging.warning("Не удалось автоматически выгрузить неделю: %s", exc)
            return None

    def _periodic_tasks(self):
        self._last_periodic_check = weekly.now_utc()
        self._auto_export_closed_week()
        try:
            if self.check_due_reminders():
                self.refresh_all()
        except (sqlite3.Error, OSError, ValueError) as exc:
            logging.warning("Ошибка проверки напоминаний: %s", exc)

    def on_close(self):
        if self.board_win is not None and self.board_win.winfo_exists():
            self.board_win.close_board()
        if self.ach_win is not None and self.ach_win.winfo_exists():
            self.ach_win.close_win()
        if self.history_win is not None and self.history_win.winfo_exists():
            self.history_win.close_win()
        self.store.close()
        self.destroy()

    def shift_status_text(self, now: dt.datetime) -> str:
        end_str = self.store.get_meta("shift_end", "18:00")
        try:
            end_t = dt.time.fromisoformat(end_str)
            target = dt.datetime.combine(now.date(), end_t)
            if target >= now:
                mins = int((target - now).total_seconds() // 60)
                return f"До конца смены ({end_str}): {mins // 60} ч {mins % 60} мин"
            return f"После {end_str} (внеплан / переработка)"
        except ValueError:
            return ""

    def _tick_clock(self):
        now = dt.datetime.now()
        self.clock_lbl.config(text=now.strftime("%d.%m.%Y  %H:%M:%S"))
        self.shift_lbl.config(text=self.shift_status_text(now))
        current = weekly.now_utc()
        if (
            self._last_periodic_check is None
            or (current - self._last_periodic_check).total_seconds() >= 30
        ):
            self._periodic_tasks()
        self.after(1000, self._tick_clock)


def import_stats_text(stats: dict[str, int]) -> str:
    return (
        f"счётчиков добавлено: {stats['counters']}, "
        f"записей журнала: {stats['logs']}, заметок: {stats['notes']}, "
        f"пропущено записей без счётчика: {stats['skipped_logs']}"
    )


def auto_import_legacy_achievements(store: Storage):
    if store.get_meta("legacy_achievements_imported") == "1":
        return None
    logs_cnt = store.conn.execute("SELECT COUNT(*) FROM counter_logs").fetchone()[0]
    notes_cnt = store.conn.execute("SELECT COUNT(*) FROM ach_notes").fetchone()[0]
    if logs_cnt > 0 or notes_cnt > 0:
        # В этой базе уже есть достижения (например, из старой версии)
        # или пользователь начал вести их до появления флага миграции.
        # Помечаем базу, чтобы удаление всех записей не воскресило старый импорт.
        store.set_meta("legacy_achievements_imported", "1")
        return None
    for candidate in LEGACY_ACH_DB_PATHS:
        if not candidate.is_file():
            continue
        try:
            stats = store.import_legacy_achievements(candidate)
        except (ValueError, OSError) as exc:
            print(
                f"Предупреждение: не удалось импортировать достижения из {candidate}: {exc}",
                file=sys.stderr,
            )
            return None
        print(f"Достижения импортированы из {candidate}: {import_stats_text(stats)}")
        return stats
    return None


def build_parser():
    parser = argparse.ArgumentParser(
        description="Дежурный экран, передача дел и учёт достижений."
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--portable",
        action="store_true",
        help="хранить базу рядом со скриптом",
    )
    group.add_argument(
        "--data-dir",
        type=Path,
        help="каталог для базы и отчётов (по умолчанию XDG_DATA_HOME)",
    )
    group.add_argument("--db", type=Path, help="путь к файлу базы SQLite")
    parser.add_argument(
        "--report-dir", type=Path, help="отдельный каталог для отчётов"
    )
    parser.add_argument(
        "--import-achievements",
        type=Path,
        metavar="PATH",
        help="импортировать достижения из старой базы и выйти",
    )
    parser.add_argument(
        "--export-week",
        action="store_true",
        help="сформировать снимок последней завершённой недели и выйти",
    )
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.db:
        db_path = args.db.expanduser().resolve()
        db_path.parent.mkdir(parents=True, exist_ok=True)
    else:
        db_path = resolve_db_path(data_dir=args.data_dir, portable=args.portable)
    report_dir = (
        args.report_dir.expanduser().resolve()
        if args.report_dir
        else db_path.parent / "reports"
    )
    backup = maintenance.backup_sqlite(db_path)
    if backup is not None:
        print(f"Резервная копия базы: {backup}")
    store = Storage(db_path)
    if args.import_achievements is not None:
        try:
            stats = store.import_legacy_achievements(args.import_achievements)
        except (ValueError, OSError) as exc:
            print(f"Ошибка импорта достижений: {exc}", file=sys.stderr)
            store.close()
            return 1
        print(f"Импорт достижений выполнен: {import_stats_text(stats)}")
        store.close()
        return 0

    auto_import_legacy_achievements(store)
    if args.export_week:
        result = weekly.latest_closed_export(
            store.conn, report_dir, notes_table="ach_notes"
        )
        state = "создан" if result["created"] else "уже существовал"
        print(
            f"Недельный отчёт {weekly.period_label(result['period_start_utc'], result['period_end_utc'])}: "
            f"{result['file_path']} (снимок {state})"
        )
        store.close()
        return 0
    app = App(store, report_dir)
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
