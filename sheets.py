"""Чтение расписания из Google Таблицы (gspread)."""
import re

# Принимаются и сокращения (Пн, Вт…), и полные названия (Понедельник, Вторник…)
DAY_MAP = {"пн": 0, "по": 0, "вт": 1, "ср": 2, "чт": 3, "че": 3, "пт": 4, "пя": 4, "сб": 5, "су": 5}
LATIN_TO_CYR = str.maketrans("ABCEHKMOPTX", "АВСЕНКМОРТХ")


def normalize_class(value: str) -> str:
    """'10 а', '10-A' -> '10А'."""
    v = re.sub(r"[\s\-]+", "", str(value)).upper()
    return v.translate(LATIN_TO_CYR)


def parse_day(value: str):
    return DAY_MAP.get(str(value).strip().lower()[:2])


def _col_index(header: list, name: str) -> int:
    names = [h.strip().lower() for h in header]
    if name.lower() not in names:
        raise ValueError(f"В таблице нет столбца «{name}»")
    return names.index(name.lower())


def parse_schedule(rows: list) -> dict:
    """rows — список строк листа 'Расписание'. Столбцы: Класс | День | Урок | Предмет | Кабинет."""
    if not rows:
        return {}
    header = rows[0]
    ci, di, li, si = (_col_index(header, n) for n in ("Класс", "День", "Урок", "Предмет"))
    try:
        ri = _col_index(header, "Кабинет")
    except ValueError:
        ri = None
    lessons = {}
    for row in rows[1:]:
        if len(row) <= max(ci, di, li, si):
            continue
        cls = normalize_class(row[ci])
        day = parse_day(row[di])
        subject = row[si].strip()
        try:
            number = int(str(row[li]).strip())
        except ValueError:
            continue
        if not cls or day is None or not subject:
            continue
        room = row[ri].strip() if ri is not None and len(row) > ri else ""
        lessons[(cls, day, number)] = (subject, room)
    return lessons


def parse_bells(rows: list) -> dict:
    """Лист 'Звонки': Урок | Начало | Конец."""
    if not rows:
        return {}
    header = rows[0]
    li, si, ei = (_col_index(header, n) for n in ("Урок", "Начало", "Конец"))
    bells = {}
    for row in rows[1:]:
        if len(row) <= max(li, si, ei):
            continue
        try:
            n = int(str(row[li]).strip())
        except ValueError:
            continue
        if row[si].strip():
            bells[n] = (row[si].strip(), row[ei].strip())
    return bells


def fetch_sheet(cfg):
    """Блокирующая функция: вызывать через asyncio.to_thread. Возвращает (lessons, bells)."""
    import gspread  # импорт здесь, чтобы разбор таблицы можно было тестировать без gspread

    gc = gspread.service_account_from_dict(cfg.google_credentials)
    sh = gc.open_by_key(cfg.sheet_id)
    lessons = parse_schedule(sh.worksheet(cfg.schedule_sheet).get_all_values())
    try:
        bells = parse_bells(sh.worksheet(cfg.bells_sheet).get_all_values())
    except gspread.WorksheetNotFound:
        bells = {}
    return lessons, bells
