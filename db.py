"""Хранилище SQLite: пользователи, кэш расписания, замены."""
import sqlite3
from datetime import date


class Database:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init()

    def _init(self):
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users(
                chat_id INTEGER PRIMARY KEY,
                class_name TEXT,
                subscribed INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS lessons(
                class_name TEXT NOT NULL, day INTEGER NOT NULL, lesson INTEGER NOT NULL,
                subject TEXT NOT NULL, room TEXT NOT NULL DEFAULT '',
                PRIMARY KEY(class_name, day, lesson)
            );
            CREATE TABLE IF NOT EXISTS bells(
                lesson INTEGER PRIMARY KEY, start TEXT NOT NULL, end TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS changes(
                class_name TEXT NOT NULL, day INTEGER NOT NULL, lesson INTEGER NOT NULL,
                valid_date TEXT NOT NULL,
                old_subject TEXT, old_room TEXT, new_subject TEXT, new_room TEXT,
                PRIMARY KEY(class_name, day, lesson, valid_date)
            );
            CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
            """
        )
        self.conn.commit()

    # ---------- пользователи ----------
    def get_user(self, chat_id: int):
        return self.conn.execute("SELECT * FROM users WHERE chat_id=?", (chat_id,)).fetchone()

    def set_class(self, chat_id: int, class_name: str):
        self.conn.execute(
            "INSERT INTO users(chat_id, class_name) VALUES(?,?) "
            "ON CONFLICT(chat_id) DO UPDATE SET class_name=excluded.class_name",
            (chat_id, class_name),
        )
        self.conn.commit()

    def set_subscription(self, chat_id: int, value: bool):
        self.conn.execute(
            "INSERT INTO users(chat_id, subscribed) VALUES(?,?) "
            "ON CONFLICT(chat_id) DO UPDATE SET subscribed=excluded.subscribed",
            (chat_id, int(value)),
        )
        self.conn.commit()

    def subscribers(self):
        return self.conn.execute(
            "SELECT chat_id, class_name FROM users WHERE subscribed=1 AND class_name IS NOT NULL"
        ).fetchall()

    def users_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    # ---------- расписание (кэш) ----------
    def has_schedule(self) -> bool:
        return self.conn.execute("SELECT 1 FROM lessons LIMIT 1").fetchone() is not None

    def all_lessons(self) -> dict:
        rows = self.conn.execute("SELECT * FROM lessons").fetchall()
        return {(r["class_name"], r["day"], r["lesson"]): (r["subject"], r["room"]) for r in rows}

    def replace_schedule(self, lessons: dict, bells: dict):
        with self.conn:
            self.conn.execute("DELETE FROM lessons")
            self.conn.executemany(
                "INSERT INTO lessons VALUES(?,?,?,?,?)",
                [(c, d, n, s, r) for (c, d, n), (s, r) in lessons.items()],
            )
            if bells:
                self.conn.execute("DELETE FROM bells")
                self.conn.executemany(
                    "INSERT INTO bells VALUES(?,?,?)", [(n, s, e) for n, (s, e) in bells.items()]
                )

    def classes(self) -> list:
        rows = self.conn.execute("SELECT DISTINCT class_name FROM lessons").fetchall()
        return [r[0] for r in rows]

    def day_lessons(self, class_name: str, day: int) -> dict:
        rows = self.conn.execute(
            "SELECT lesson, subject, room FROM lessons WHERE class_name=? AND day=? ORDER BY lesson",
            (class_name, day),
        ).fetchall()
        return {r["lesson"]: (r["subject"], r["room"]) for r in rows}

    def bells(self) -> dict:
        rows = self.conn.execute("SELECT * FROM bells ORDER BY lesson").fetchall()
        return {r["lesson"]: (r["start"], r["end"]) for r in rows}

    # ---------- замены ----------
    def add_changes(self, changes: list):
        with self.conn:
            self.conn.executemany(
                "INSERT OR REPLACE INTO changes VALUES(?,?,?,?,?,?,?,?)",
                [
                    (c["class_name"], c["day"], c["lesson"], c["valid_date"].isoformat(),
                     c["old_subject"], c["old_room"], c["new_subject"], c["new_room"])
                    for c in changes
                ],
            )

    def purge_changes(self, today: date):
        with self.conn:
            self.conn.execute("DELETE FROM changes WHERE valid_date < ?", (today.isoformat(),))

    def changes_for(self, class_name: str, day: int, on: date) -> dict:
        rows = self.conn.execute(
            "SELECT * FROM changes WHERE class_name=? AND day=? AND valid_date=?",
            (class_name, day, on.isoformat()),
        ).fetchall()
        return {r["lesson"]: dict(r) for r in rows}

    # ---------- служебное ----------
    def get_meta(self, key: str):
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str):
        self.conn.execute(
            "INSERT INTO meta VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        self.conn.commit()
