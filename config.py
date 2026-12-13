"""Настройки бота. Всё берётся из переменных окружения (или файла .env)."""
import os
import json
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


@dataclass
class Config:
    bot_token: str
    sheet_id: str
    google_credentials: dict
    timezone: str = "Asia/Yekaterinburg"      # часовой пояс школы (Нефтеюганск = UTC+5)
    broadcast_time: str = "07:30"             # время ежедневной рассылки
    refresh_seconds: int = 300                # как часто перечитывать таблицу
    db_path: str = "bot.db"
    port: int = 8080                          # порт для health-check (нужен Render)
    schedule_sheet: str = "Расписание"        # название листа с уроками
    bells_sheet: str = "Звонки"               # название листа со звонками
    admin_ids: list = field(default_factory=list)


def _load_credentials() -> dict:
    """JSON ключ сервисного аккаунта: либо строкой в переменной, либо файлом."""
    raw = os.getenv("GOOGLE_CREDENTIALS_JSON")
    if raw:
        return json.loads(raw)
    path = os.getenv("GOOGLE_CREDENTIALS_FILE", "credentials.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    raise RuntimeError(
        "Не найден ключ Google: задайте GOOGLE_CREDENTIALS_JSON или положите credentials.json"
    )


def load_config() -> Config:
    token = os.getenv("BOT_TOKEN")
    sheet_id = os.getenv("SHEET_ID")
    if not token or not sheet_id:
        raise RuntimeError("Задайте BOT_TOKEN и SHEET_ID в переменных окружения")
    return Config(
        bot_token=token,
        sheet_id=sheet_id,
        google_credentials=_load_credentials(),
        timezone=os.getenv("TZ_NAME", "Asia/Yekaterinburg"),
        broadcast_time=os.getenv("BROADCAST_TIME", "07:30"),
        refresh_seconds=int(os.getenv("REFRESH_SECONDS", "300")),
        db_path=os.getenv("DB_PATH", "bot.db"),
        port=int(os.getenv("PORT", "8080")),
        schedule_sheet=os.getenv("SCHEDULE_SHEET", "Расписание"),
        bells_sheet=os.getenv("BELLS_SHEET", "Звонки"),
        admin_ids=[int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()],
    )
