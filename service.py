"""Логика бота без привязки к Telegram: обновление кэша, поиск замен, форматирование."""
import asyncio
import html
import logging
import re
from datetime import date, timedelta

log = logging.getLogger("service")

DAYS_FULL = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота"]
DAYS_SHORT = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб"]
MASS_CHANGE_RATIO = 0.5   # если изменилось больше половины уроков — это новое расписание, а не замены


def next_date_for_weekday(weekday: int, today: date) -> date:
    """Ближайшая дата (включая сегодня) с таким днём недели."""
    return today + timedelta(days=(weekday - today.weekday()) % 7)


def find_changes(old: dict, new: dict, today: date) -> list:
    """Сравнивает старую и новую версии таблицы, возвращает список замен."""
    changes = []
    for key in set(old) | set(new):
        o, n = old.get(key), new.get(key)
        if o == n:
            continue
        cls, day, lesson = key
        changes.append({
            "class_name": cls, "day": day, "lesson": lesson,
            "valid_date": next_date_for_weekday(day, today),
            "old_subject": o[0] if o else None, "old_room": o[1] if o else None,
            "new_subject": n[0] if n else None, "new_room": n[1] if n else None,
        })
    return changes


async def refresh(db, fetcher, today: date) -> int:
    """Читает таблицу, обновляет кэш и записывает найденные замены.
    При ошибке кэш не трогается. Возвращает число найденных замен."""
    lessons, bells = await asyncio.to_thread(fetcher)
    if not lessons:
        raise ValueError("Таблица пуста или в ней нет корректных строк")
    old = db.all_lessons()
    changes = []
    if old:
        changes = find_changes(old, lessons, today)
        if len(changes) > MASS_CHANGE_RATIO * max(len(old), 1):
            log.warning("Изменено %d уроков — считаю это новым расписанием, замены не помечаю", len(changes))
            changes = []
    db.replace_schedule(lessons, bells)
    db.purge_changes(today)
    db.add_changes(changes)
    return len(changes)


def class_sort_key(name: str):
    m = re.match(r"(\d+)(.*)", name)
    return (int(m.group(1)), m.group(2)) if m else (999, name)


def _fmt(subject: str, room: str) -> str:
    s = html.escape(subject)
    return f"{s} · {html.escape(room)}" if room else s


def _day_lines(db, cls: str, day: int, on: date) -> list:
    lessons = db.day_lessons(cls, day)
    changes = db.changes_for(cls, day, on)
    bells = db.bells()
    lines = []
    for n in sorted(set(lessons) | set(changes)):
        start = f"{bells[n][0]}  " if n in bells else ""
        ch = changes.get(n)
        if n in lessons:
            subject, room = lessons[n]
            lines.append(f"{n}. {start}{_fmt(subject, room)}")
            if ch:
                was = _fmt(ch["old_subject"], ch["old_room"]) if ch["old_subject"] else "—"
                lines.append(f"     ⚠️ <b>ЗАМЕНА</b> (было: {was})")
        elif ch and ch["old_subject"]:
            lines.append(f"{n}. {start}<s>{_fmt(ch['old_subject'], ch['old_room'])}</s>")
            lines.append("     ⚠️ <b>ЗАМЕНА</b>: урок отменён")
    return lines


def format_day(db, cls: str, on: date, label: str) -> str:
    title = f"<b>Расписание {label}, {html.escape(cls)}</b>"
    day = on.weekday()
    if day == 6:
        return f"{title}\n\nВоскресенье — занятий нет 🙂"
    lines = _day_lines(db, cls, day, on)
    if not lines:
        return f"{title}\n\nНа этот день в расписании ничего нет."
    return title + "\n\n" + "\n".join(lines)


def format_week(db, cls: str, today: date) -> str:
    monday = today - timedelta(days=today.weekday())
    if today.weekday() == 6:                       # в воскресенье показываем следующую неделю
        monday += timedelta(days=7)
    out = [f"<b>Расписание на неделю, {html.escape(cls)}</b>"]
    for d in range(6):
        on = monday + timedelta(days=d)
        lines = _day_lines(db, cls, d, on)
        out.append(f"\n<b>{DAYS_FULL[d]}</b> ({on:%d.%m})")
        out.extend(lines or ["—"])
    return "\n".join(out)


def format_bells(db) -> str:
    bells = db.bells()
    if not bells:
        return "Расписание звонков пока не заполнено."
    lines = [f"{n}. {s} – {e}" for n, (s, e) in sorted(bells.items())]
    return "<b>Расписание звонков</b>\n\n" + "\n".join(lines)
