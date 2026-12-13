import asyncio
import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import service
from db import Database
from sheets import normalize_class, parse_bells, parse_day, parse_schedule

SCHEDULE_ROWS = [
    ["Класс", "День", "Урок", "Предмет", "Кабинет"],
    ["10 а", "Понедельник", "1", "Алгебра", "204"],
    ["10А", "пн", "2", "Физика", "301"],
    ["10A", "Пн", "3", "Информатика", "105"],     # латинская A
    ["10А", "Пн", "4", "Русский язык", "202"],
    ["10Б", "Вт", "1", "История", "110"],
    ["", "Пн", "1", "Мусор", "1"],                 # пустой класс — пропуск
    ["10А", "Пн", "x", "Мусор", "1"],              # не число — пропуск
]
BELLS_ROWS = [["Урок", "Начало", "Конец"], ["1", "08:30", "09:15"], ["2", "09:20", "10:05"],
              ["3", "10:10", "10:55"], ["4", "11:00", "11:45"]]


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class ParseTests(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize_class("10 а"), "10А")
        self.assertEqual(normalize_class("10-A"), "10А")
        self.assertEqual(parse_day("Понедельник"), 0)
        self.assertEqual(parse_day("сб"), 5)
        self.assertIsNone(parse_day("вс"))

    def test_schedule(self):
        s = parse_schedule(SCHEDULE_ROWS)
        self.assertEqual(len(s), 5)
        self.assertEqual(s[("10А", 0, 3)], ("Информатика", "105"))

    def test_bells(self):
        self.assertEqual(parse_bells(BELLS_ROWS)[2], ("09:20", "10:05"))

    def test_missing_column(self):
        with self.assertRaises(ValueError):
            parse_schedule([["Класс", "День"], ["10А", "Пн"]])


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.monday = date(2026, 12, 14)          # понедельник
        self.base = parse_schedule(SCHEDULE_ROWS)
        self.bells = parse_bells(BELLS_ROWS)

    def refresh(self, lessons, today=None):
        return run(service.refresh(self.db, lambda: (lessons, self.bells), today or self.monday))

    def test_first_load_has_no_changes(self):
        self.assertEqual(self.refresh(self.base), 0)
        self.assertEqual(self.db.classes().__len__(), 2)

    def test_format_day(self):
        self.refresh(self.base)
        text = service.format_day(self.db, "10А", self.monday, "на сегодня")
        self.assertIn("Расписание на сегодня, 10А", text)
        self.assertIn("1. 08:30  Алгебра · 204", text)
        self.assertNotIn("ЗАМЕНА", text)

    def test_substitution_detected_and_highlighted(self):
        self.refresh(self.base)
        new = dict(self.base)
        new[("10А", 0, 2)] = ("Химия", "305")
        self.assertEqual(self.refresh(new), 1)
        text = service.format_day(self.db, "10А", self.monday, "на сегодня")
        self.assertIn("Химия · 305", text)
        self.assertIn("ЗАМЕНА", text)
        self.assertIn("было: Физика · 301", text)
        # у другого класса замены нет
        self.assertNotIn("ЗАМЕНА", service.format_day(self.db, "10Б", date(2026, 12, 15), "на завтра"))

    def test_cancelled_lesson(self):
        self.refresh(self.base)
        new = dict(self.base)
        del new[("10А", 0, 4)]
        self.refresh(new)
        text = service.format_day(self.db, "10А", self.monday, "на сегодня")
        self.assertIn("урок отменён", text)
        self.assertIn("<s>Русский язык · 202</s>", text)

    def test_change_expires_after_that_day(self):
        self.refresh(self.base)
        new = dict(self.base)
        new[("10А", 0, 2)] = ("Химия", "305")
        self.refresh(new)
        next_monday = date(2026, 12, 21)
        self.assertNotIn("ЗАМЕНА", service.format_day(self.db, "10А", next_monday, "на сегодня"))
        self.db.purge_changes(next_monday)
        self.assertEqual(self.db.changes_for("10А", 0, self.monday), {})

    def test_change_for_future_day_is_shown_on_that_date(self):
        self.refresh(self.base)
        new = dict(self.base)
        new[("10Б", 1, 1)] = ("Биология", "212")
        self.refresh(new)                           # сегодня понедельник, замена на вторник
        tomorrow = date(2026, 12, 15)
        self.assertIn("ЗАМЕНА", service.format_day(self.db, "10Б", tomorrow, "на завтра"))

    def test_mass_change_is_new_schedule(self):
        self.refresh(self.base)
        new = {k: ("Другое", "1") for k in self.base}
        self.assertEqual(self.refresh(new), 0)

    def test_cache_survives_failed_refresh(self):
        self.refresh(self.base)

        def broken():
            raise ConnectionError("Google недоступен")
        with self.assertRaises(ConnectionError):
            run(service.refresh(self.db, broken, self.monday))
        with self.assertRaises(ValueError):          # пустая таблица тоже не затирает кэш
            run(service.refresh(self.db, lambda: ({}, {}), self.monday))
        self.assertIn("Алгебра", service.format_day(self.db, "10А", self.monday, "на сегодня"))

    def test_sunday_and_week_and_bells(self):
        self.refresh(self.base)
        sunday = date(2026, 12, 20)
        self.assertIn("занятий нет", service.format_day(self.db, "10А", sunday, "на сегодня"))
        week = service.format_week(self.db, "10А", self.monday)
        self.assertIn("Понедельник", week)
        self.assertIn("Суббота", week)
        self.assertIn("1. 08:30 – 09:15", service.format_bells(self.db))

    def test_html_escaped(self):
        rows = [["Класс", "День", "Урок", "Предмет", "Кабинет"], ["10А", "Пн", "1", "Т<b>", "1"]]
        self.refresh(parse_schedule(rows))
        self.assertIn("Т&lt;b&gt;", service.format_day(self.db, "10А", self.monday, "на сегодня"))

    def test_subscriptions(self):
        self.db.set_class(1, "10А")
        self.db.set_subscription(1, True)
        self.db.set_subscription(2, True)           # без класса — не получает рассылку
        self.assertEqual([s["chat_id"] for s in self.db.subscribers()], [1])
        self.db.set_subscription(1, False)
        self.assertEqual(self.db.subscribers(), [])

    def test_class_sort(self):
        self.assertEqual(sorted(["11А", "10Б", "9А", "10А"], key=service.class_sort_key),
                         ["9А", "10А", "10Б", "11А"])


if __name__ == "__main__":
    unittest.main()
