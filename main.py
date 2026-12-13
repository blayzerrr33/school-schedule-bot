"""Telegram-бот «Школьное расписание»: точка входа."""
import asyncio
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiohttp import web

import service
from config import load_config
from db import Database
from sheets import fetch_sheet

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("bot")

cfg = load_config()
db = Database(cfg.db_path)
tz = ZoneInfo(cfg.timezone)
dp = Dispatcher()


def now():
    return datetime.now(tz)


# ---------------- клавиатуры ----------------
def class_keyboard() -> InlineKeyboardMarkup:
    classes = sorted(db.classes(), key=service.class_sort_key)
    rows, row = [], []
    for c in classes:
        row.append(InlineKeyboardButton(text=c, callback_data=f"cls:{c}"))
        if len(row) == 4:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def main_keyboard(subscribed: bool) -> InlineKeyboardMarkup:
    sub = ("🔕 Отключить рассылку", "do:unsub") if subscribed else (f"🔔 Рассылка {cfg.broadcast_time}", "do:sub")
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Сегодня", callback_data="do:today"),
         InlineKeyboardButton(text="Завтра", callback_data="do:tomorrow"),
         InlineKeyboardButton(text="Неделя", callback_data="do:week")],
        [InlineKeyboardButton(text="🔔 Звонки", callback_data="do:bells"),
         InlineKeyboardButton(text=sub[0], callback_data=sub[1])],
        [InlineKeyboardButton(text="Сменить класс", callback_data="do:class")],
    ])


# ---------------- общая логика ответов ----------------
def build_reply(chat_id: int, action: str):
    """Возвращает (текст, клавиатура) для действия пользователя."""
    user = db.get_user(chat_id)
    cls = user["class_name"] if user else None
    subscribed = bool(user and user["subscribed"])

    if action == "bells":
        return service.format_bells(db), main_keyboard(subscribed)
    if action == "class" or not cls:
        if not db.has_schedule():
            return "Расписание пока не загружено. Попробуйте чуть позже.", None
        return "Выберите ваш класс:", class_keyboard()

    today = now().date()
    if action == "today":
        text = service.format_day(db, cls, today, "на сегодня")
    elif action == "tomorrow":
        text = service.format_day(db, cls, today + timedelta(days=1), "на завтра")
    elif action == "week":
        text = service.format_week(db, cls, today)
    elif action == "sub":
        db.set_subscription(chat_id, True)
        text, subscribed = f"Готово! Буду присылать расписание каждый день в {cfg.broadcast_time}.", True
    elif action == "unsub":
        db.set_subscription(chat_id, False)
        text, subscribed = "Рассылка отключена.", False
    else:
        text = "Неизвестное действие."
    return text, main_keyboard(subscribed)


HELP = (
    "<b>Школьное расписание</b>\n\n"
    "/today — расписание на сегодня\n"
    "/tomorrow — на завтра\n"
    "/week — на неделю\n"
    "/bells — расписание звонков\n"
    "/class — сменить класс\n"
    "/subscribe, /unsubscribe — ежедневная рассылка\n"
    "/help — эта справка\n\n"
    "Замены отмечаются значком ⚠️ ЗАМЕНА."
)


# ---------------- команды ----------------
@dp.message(CommandStart())
async def cmd_start(m: Message):
    await m.answer("Привет! Я показываю расписание и замены. Выберите класс 👇")
    text, kb = build_reply(m.chat.id, "class")
    await m.answer(text, reply_markup=kb)


@dp.message(Command("help"))
async def cmd_help(m: Message):
    await m.answer(HELP)


def _command(action: str):
    async def handler(m: Message):
        text, kb = build_reply(m.chat.id, action)
        await m.answer(text, reply_markup=kb)
    return handler


for _name in ("today", "tomorrow", "week", "bells", "class"):
    dp.message.register(_command(_name), Command(_name))
dp.message.register(_command("sub"), Command("subscribe"))
dp.message.register(_command("unsub"), Command("unsubscribe"))


@dp.message(Command("stats"))
async def cmd_stats(m: Message):
    if m.chat.id in cfg.admin_ids:
        await m.answer(f"Пользователей: {db.users_count()}\nПодписчиков: {len(db.subscribers())}\n"
                       f"Классов в таблице: {len(db.classes())}\nОбновлено: {db.get_meta('last_refresh') or '—'}")


# ---------------- кнопки ----------------
@dp.callback_query(F.data.startswith("cls:"))
async def pick_class(c: CallbackQuery):
    cls = c.data.split(":", 1)[1]
    db.set_class(c.message.chat.id, cls)
    user = db.get_user(c.message.chat.id)
    await c.message.edit_text(f"Класс выбран: <b>{cls}</b>. Что показать?",
                              reply_markup=main_keyboard(bool(user["subscribed"])))
    await c.answer()


@dp.callback_query(F.data.startswith("do:"))
async def do_action(c: CallbackQuery):
    text, kb = build_reply(c.message.chat.id, c.data.split(":", 1)[1])
    try:
        await c.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:       # «message is not modified»
        pass
    await c.answer()


# ---------------- фоновые задачи ----------------
async def refresh_loop():
    while True:
        try:
            found = await service.refresh(db, lambda: fetch_sheet(cfg), now().date())
            db.set_meta("last_refresh", now().strftime("%d.%m.%Y %H:%M"))
            log.info("Таблица обновлена, замен: %d", found)
        except Exception as e:           # таблица недоступна — работаем по кэшу
            log.error("Не удалось обновить таблицу, использую кэш: %s", e)
        await asyncio.sleep(cfg.refresh_seconds)


async def broadcast_loop(bot: Bot):
    while True:
        await asyncio.sleep(20)
        t = now()
        today = t.date().isoformat()
        if t.strftime("%H:%M") != cfg.broadcast_time or db.get_meta("last_broadcast") == today:
            continue
        db.set_meta("last_broadcast", today)
        if t.weekday() == 6:             # в воскресенье не рассылаем
            continue
        sent = 0
        for sub in db.subscribers():
            try:
                text = service.format_day(db, sub["class_name"], t.date(), "на сегодня")
                await bot.send_message(sub["chat_id"], text, reply_markup=main_keyboard(True))
                sent += 1
            except TelegramForbiddenError:   # пользователь заблокировал бота
                db.set_subscription(sub["chat_id"], False)
            except Exception as e:
                log.warning("Рассылка %s: %s", sub["chat_id"], e)
            await asyncio.sleep(0.05)        # лимиты Telegram
        log.info("Рассылка отправлена: %d", sent)


async def start_health_server():
    """Мини-сервер для хостинга: Render ждёт открытый порт, а UptimeRobot может пинговать /health."""
    async def ok(_):
        return web.Response(text="ok")
    app = web.Application()
    app.add_routes([web.get("/", ok), web.get("/health", ok)])
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", cfg.port).start()


async def main():
    bot = Bot(cfg.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    await start_health_server()
    tasks = [asyncio.create_task(refresh_loop()), asyncio.create_task(broadcast_loop(bot))]
    try:
        await dp.start_polling(bot)
    finally:
        for t in tasks:
            t.cancel()


if __name__ == "__main__":
    asyncio.run(main())
