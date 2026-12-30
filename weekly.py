"""Недельные отчёты с отсечением в четверг 16:00 по Москве.

Модуль не зависит от Tk и используется как в ach.py, так и в duty_hub2.py.
Внутри базы время хранится в UTC в формате ISO 8601, на экране — в МСК.
"""

import hashlib
import json
import os
import sqlite3
import tempfile
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # Python 3.8 и старше не поддерживаются, но импорт не должен ломать модуль
    ZoneInfo = None
    ZoneInfoNotFoundError = Exception

try:
    MOSCOW = ZoneInfo("Europe/Moscow") if ZoneInfo is not None else None
except ZoneInfoNotFoundError:
    MOSCOW = None

# UTC+3 действует в Москве постоянно с 2014 года. Запасной вариант нужен
# для Windows без пакета tzdata; в Astra Linux используется системная база.
if MOSCOW is None:
    MOSCOW = timezone(timedelta(hours=3), "MSK")

UTC = timezone.utc
CUTOFF_WEEKDAY = 3  # четверг, понедельник = 0
CUTOFF_TIME = time(16, 0)
TIMEZONE_NAME = "Europe/Moscow"


def now_utc(value=None):
    if value is None:
        return datetime.now(UTC)
    if isinstance(value, str):
        return parse_utc(value)
    if value.tzinfo is None:
        value = value.replace(tzinfo=MOSCOW)
    return value.astimezone(UTC)


def iso_utc(value):
    return now_utc(value).isoformat(timespec="seconds")


def parse_utc(value):
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def to_msk(value):
    return now_utc(value).astimezone(MOSCOW)


def format_msk(value, pattern="%d.%m.%Y %H:%M"):
    return to_msk(value).strftime(pattern)


def latest_cutoff(now=None):
    """Последний момент четверга 16:00 МСК, наступивший не позже now."""
    local = to_msk(now)
    days_since_thursday = (local.weekday() - CUTOFF_WEEKDAY) % 7
    candidate = (local - timedelta(days=days_since_thursday)).replace(
        hour=CUTOFF_TIME.hour,
        minute=CUTOFF_TIME.minute,
        second=0,
        microsecond=0,
    )
    if local < candidate:
        candidate -= timedelta(days=7)
    return candidate.astimezone(UTC)


def current_period(now=None):
    """Открытый сейчас период [чт16:00; следующий чт16:00)."""
    start = latest_cutoff(now)
    return start, start + timedelta(days=7)


def last_closed_period(now=None):
    """Последний завершённый период [чт16:00; чт16:00)."""
    end = latest_cutoff(now)
    return end - timedelta(days=7), end


def period_label(start, end):
    return f"{format_msk(start)} — {format_msk(end)} МСК"


def seconds_until_close(now=None):
    current = now_utc(now)
    return max(0, int((current_period(current)[1] - current).total_seconds()))


def format_countdown(seconds):
    seconds = max(0, int(seconds))
    days, remainder = divmod(seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes = remainder // 60
    if days:
        return f"{days} д {hours} ч {minutes} мин"
    if hours:
        return f"{hours} ч {minutes} мин"
    return f"{minutes} мин"


def legacy_timestamp_to_utc(value):
    """Старые записи хранили только дату; считаем их внесёнными в полдень МСК."""
    text = str(value).strip()
    if len(text) == 10:
        day = date.fromisoformat(text)
        parsed = datetime.combine(day, time(12, 0), tzinfo=MOSCOW)
    else:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=MOSCOW)
    return iso_utc(parsed)


def ensure_occurred_column(conn, table):
    columns = {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}
    if not columns:
        raise RuntimeError(f"Таблица {table} не найдена")
    if "occurred_at_utc" not in columns:
        conn.execute(f'ALTER TABLE "{table}" ADD COLUMN occurred_at_utc TEXT')
    rows = conn.execute(
        f'SELECT rowid, created_at FROM "{table}" '
        "WHERE occurred_at_utc IS NULL OR occurred_at_utc = ''"
    ).fetchall()
    for rowid, created_at in rows:
        conn.execute(
            f'UPDATE "{table}" SET occurred_at_utc = ? WHERE rowid = ?',
            (legacy_timestamp_to_utc(created_at), rowid),
        )


def ensure_schema(conn, notes_table="notes"):
    ensure_occurred_column(conn, "counter_logs")
    ensure_occurred_column(conn, notes_table)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS weekly_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            period_start_utc TEXT NOT NULL UNIQUE,
            period_end_utc TEXT NOT NULL,
            generated_at_utc TEXT NOT NULL,
            timezone TEXT NOT NULL,
            report_text TEXT NOT NULL,
            summary_json TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            file_name TEXT NOT NULL
        )
        """
    )


def _write_atomic(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def _available_file_name(report_dir: Path, base_name: str) -> str:
    candidate = base_name
    stem = Path(base_name).stem
    suffix = Path(base_name).suffix
    index = 1
    while (report_dir / candidate).exists():
        candidate = f"{stem}_{index}{suffix}"
        index += 1
    return candidate


def _report_dict(row, report_dir: Path):
    return {
        "period_start_utc": row[0],
        "period_end_utc": row[1],
        "generated_at_utc": row[2],
        "report_text": row[3],
        "summary_json": row[4],
        "sha256": row[5],
        "file_name": row[6],
        "file_path": report_dir / row[6],
    }


def _fetch_report(conn, start_iso):
    row = conn.execute(
        """
        SELECT period_start_utc, period_end_utc, generated_at_utc,
               report_text, summary_json, sha256, file_name
        FROM weekly_reports WHERE period_start_utc = ?
        """,
        (start_iso,),
    ).fetchone()
    return row


def build_weekly_snapshot(conn, period_start, period_end, now=None, notes_table="notes"):
    start_iso = iso_utc(period_start)
    end_iso = iso_utc(period_end)
    generated = now_utc(now)
    counters = conn.execute(
        """
        SELECT c.name, COALESCE(SUM(l.delta), 0) AS total
        FROM counters c
        LEFT JOIN counter_logs l
               ON c.id = l.counter_id
              AND l.occurred_at_utc >= ?
              AND l.occurred_at_utc < ?
        GROUP BY c.id
        HAVING COALESCE(SUM(l.delta), 0) > 0
        ORDER BY c.id
        """,
        (start_iso, end_iso),
    ).fetchall()
    notes = conn.execute(
        f"""
        SELECT text, occurred_at_utc FROM "{notes_table}"
        WHERE occurred_at_utc >= ? AND occurred_at_utc < ?
        ORDER BY occurred_at_utc, id
        """,
        (start_iso, end_iso),
    ).fetchall()

    summary_counters = [{"name": name, "total": int(total)} for name, total in counters]
    summary_notes = [
        {"text": text, "occurred_at_utc": occurred_at}
        for text, occurred_at in notes
    ]
    lines = [
        "Достижения за отчётную неделю",
        f"Период: {period_label(start_iso, end_iso)}",
        f"Сформировано: {format_msk(generated)} МСК",
        "",
        "Типовые достижения:",
    ]
    if summary_counters:
        lines.extend(f"- {item['name']}: {item['total']}" for item in summary_counters)
    else:
        lines.append("- нет положительных достижений")
    lines.extend(["", "Нетиповые достижения:"])
    if summary_notes:
        lines.extend(
            f"- [{format_msk(item['occurred_at_utc'])}] {item['text']}"
            for item in summary_notes
        )
    else:
        lines.append("- нет записей")
    report_text = "\n".join(lines) + "\n"
    summary_json = json.dumps(
        {"counters": summary_counters, "notes": summary_notes},
        ensure_ascii=False,
        sort_keys=True,
    )
    return {
        "period_start_utc": start_iso,
        "period_end_utc": end_iso,
        "generated_at_utc": iso_utc(generated),
        "report_text": report_text,
        "summary_json": summary_json,
        "sha256": hashlib.sha256(report_text.encode("utf-8")).hexdigest(),
    }


def finalize_period(
    conn,
    report_dir,
    period_start,
    period_end,
    now=None,
    notes_table="notes",
):
    """Создаёт неизменяемый снимок периода или возвращает уже созданный."""
    report_dir = Path(report_dir)
    start_iso = iso_utc(period_start)
    end_iso = iso_utc(period_end)
    existing = _fetch_report(conn, start_iso)
    if existing is not None:
        result = _report_dict(existing, report_dir)
        if not result["file_path"].exists():
            _write_atomic(result["file_path"], result["report_text"])
        result["created"] = False
        return result

    snapshot = build_weekly_snapshot(
        conn, period_start, period_end, now=now, notes_table=notes_table
    )
    report_dir.mkdir(parents=True, exist_ok=True)
    base_name = (
        f"report_week_{to_msk(period_end).strftime('%Y-%m-%d_%H%M')}.txt"
    )
    file_name = _available_file_name(report_dir, base_name)
    file_path = report_dir / file_name
    _write_atomic(file_path, snapshot["report_text"])
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO weekly_reports(
                    period_start_utc, period_end_utc, generated_at_utc, timezone,
                    report_text, summary_json, sha256, file_name
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot["period_start_utc"],
                    snapshot["period_end_utc"],
                    snapshot["generated_at_utc"],
                    TIMEZONE_NAME,
                    snapshot["report_text"],
                    snapshot["summary_json"],
                    snapshot["sha256"],
                    file_name,
                ),
            )
    except sqlite3.IntegrityError:
        existing = _fetch_report(conn, start_iso)
        if existing is None:
            if file_path.exists():
                file_path.unlink()
            raise
        result = _report_dict(existing, report_dir)
        if result["file_name"] != file_name and file_path.exists():
            file_path.unlink()
        if not result["file_path"].exists():
            _write_atomic(result["file_path"], result["report_text"])
        result["created"] = False
        return result
    except Exception:
        if file_path.exists():
            file_path.unlink()
        raise
    result = dict(snapshot)
    result["file_name"] = file_name
    result["file_path"] = file_path
    result["created"] = True
    return result


def latest_closed_export(conn, report_dir, now=None, notes_table="notes"):
    start, end = last_closed_period(now)
    return finalize_period(
        conn, report_dir, start, end, now=now, notes_table=notes_table
    )


def year_report_text(conn, now=None, notes_table="notes"):
    current = now_utc(now)
    year = to_msk(current).year
    start = datetime(year, 1, 1, tzinfo=MOSCOW)
    start_iso = iso_utc(start)
    end_iso = iso_utc(current)
    counters = conn.execute(
        """
        SELECT c.name, COALESCE(SUM(l.delta), 0) AS total
        FROM counters c
        LEFT JOIN counter_logs l
               ON c.id = l.counter_id
              AND l.occurred_at_utc >= ?
              AND l.occurred_at_utc <= ?
        GROUP BY c.id
        HAVING COALESCE(SUM(l.delta), 0) > 0
        ORDER BY c.id
        """,
        (start_iso, end_iso),
    ).fetchall()
    notes = conn.execute(
        f"""
        SELECT text, occurred_at_utc FROM "{notes_table}"
        WHERE occurred_at_utc >= ? AND occurred_at_utc <= ?
        ORDER BY occurred_at_utc, id
        """,
        (start_iso, end_iso),
    ).fetchall()
    lines = [
        f"Достижения за {year} год",
        f"Период: {format_msk(start, '%d.%m.%Y')} — {format_msk(current, '%d.%m.%Y %H:%M')} МСК",
        "",
        "Типовые достижения:",
    ]
    if counters:
        lines.extend(f"- {name}: {int(total)}" for name, total in counters)
    else:
        lines.append("- нет положительных достижений")
    lines.extend(["", "Нетиповые достижения:"])
    if notes:
        lines.extend(
            f"- [{format_msk(occurred_at)}] {text}"
            for text, occurred_at in notes
        )
    else:
        lines.append("- нет записей")
    return "\n".join(lines) + "\n"
