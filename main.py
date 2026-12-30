import asyncio
import ipaddress
import logging
import os
import re
from urllib.parse import quote

import aiohttp
import dns.resolver
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton

TOKEN = os.getenv("BOT_TOKEN")
if not TOKEN:
    raise RuntimeError("BOT_TOKEN is not set. Add it in FadeHost environment variables.")

logging.basicConfig(level=logging.INFO)
bot = Bot(TOKEN)
dp = Dispatcher()

MENU = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="🔎 Username"), KeyboardButton(text="✉️ Email")],
        [KeyboardButton(text="🌐 Домен"), KeyboardButton(text="🛰 IP")],
        [KeyboardButton(text="ℹ️ О боте"), KeyboardButton(text="🛡 Правила")],
    ],
    resize_keyboard=True,
)

HELP_TEXT = (
    "Пришли значение для проверки:\n"
    "• Username — ник без @\n"
    "• Email — адрес электронной почты\n"
    "• Домен — например example.com\n"
    "• IP — публичный IPv4 или IPv6\n\n"
    "Проверки используют только открытые технические источники. "
    "Они не подтверждают личность владельца и не ищут закрытые базы."
)

# The bot stores only the current mode in memory; no query history is saved.
user_modes = {}


def clean_domain(value: str) -> str:
    value = value.strip().lower().rstrip(".")
    if "://" in value:
        value = value.split("://", 1)[1]
    value = value.split("/", 1)[0].split(":", 1)[0]
    value = value.encode("idna").decode("ascii")
    if len(value) > 253 or not re.fullmatch(
        r"(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", value
    ):
        raise ValueError("Некорректное имя домена.")
    return value


async def dns_records(domain: str):
    result = []
    for record_type in ("A", "AAAA", "MX", "NS", "TXT"):
        try:
            answers = await asyncio.to_thread(dns.resolver.resolve, domain, record_type, lifetime=4)
            values = [str(x).strip('"') for x in answers]
            result.append(f"{record_type}: " + ", ".join(values[:6]))
        except Exception:
            result.append(f"{record_type}: нет данных")
    return result


async def lookup_domain(domain: str):
    lines = [f"🌐 ДОМЕН: {domain}", "", "DNS-записи:"]
    lines.extend(await dns_records(domain))
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
            async with session.get(f"https://rdap.org/domain/{quote(domain)}") as response:
                if response.status == 200:
                    data = await response.json(content_type=None)
                    events = data.get("events", [])
                    dates = [f"{e.get('eventAction')}: {e.get('eventDate')}" for e in events if e.get("eventDate")]
                    lines += ["", "RDAP (регистрационные сведения):"]
                    lines += dates[:5] or ["Даты регистрации не опубликованы."]
                    lines.append("Источник: rdap.org")
                else:
                    lines += ["", f"RDAP: сервис вернул HTTP {response.status}."]
    except Exception:
        lines += ["", "RDAP: временно недоступен."]
    return "\n".join(lines)


async def lookup_ip(value: str):
    try:
        address = ipaddress.ip_address(value.strip())
    except ValueError:
        raise ValueError("Введи корректный IP-адрес.")
    if not address.is_global:
        raise ValueError("Принимаются только публичные IP-адреса.")
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
        async with session.get(f"https://ipwho.is/{address}") as response:
            data = await response.json(content_type=None)
    if not data.get("success", True):
        raise ValueError("Сервис не смог определить сведения об этом IP.")
    connection = data.get("connection") or {}
    return (
        f"🛰 IP: {address}\n\n"
        f"Страна: {data.get('country', 'нет данных')}\n"
        f"Регион: {data.get('region', 'нет данных')}\n"
        f"Город: {data.get('city', 'нет данных')}\n"
        f"Провайдер: {connection.get('isp', 'нет данных')}\n"
        f"Организация: {connection.get('org', 'нет данных')}\n"
        f"ASN: {connection.get('asn', 'нет данных')}\n\n"
        "Важно: геолокация IP приблизительная и не указывает точный адрес или личность человека.\n"
        "Источник: ipwho.is"
    )


async def lookup_email(value: str):
    email = value.strip()
    if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise ValueError("Похоже, адрес электронной почты введён неправильно.")
    domain = clean_domain(email.rsplit("@", 1)[1])
    try:
        mx = await asyncio.to_thread(dns.resolver.resolve, domain, "MX", lifetime=4)
        mx_records = ", ".join(sorted(str(x.exchange).rstrip(".") for x in mx)[:6])
        mx_text = mx_records
        mx_status = "MX-записи найдены"
    except Exception:
        mx_text = "Не найдены или не удалось получить"
        mx_status = "MX-записи отсутствуют/недоступны"
    return (
        f"✉️ EMAIL: {email}\n\n"
        f"Формат: корректный\n"
        f"Домен: {domain}\n"
        f"Почтовая инфраструктура: {mx_status}\n"
        f"MX: {mx_text}\n\n"
        "Это НЕ проверка существования почтового ящика или его владельца.\n"
        "Закрытые базы и утечки не используются."
    )


async def lookup_username(value: str):
    username = value.strip().lstrip("@")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,39}", username):
        raise ValueError("Используй ник из букв, цифр, точек, дефисов или подчёркиваний (до 39 символов).")
    urls = {
        "GitHub": f"https://api.github.com/users/{quote(username)}",
        "GitLab": f"https://gitlab.com/api/v4/users?username={quote(username)}",
    }
    lines = [f"🔎 USERNAME: {username}", "", "Проверка публичных профилей:"]
    timeout = aiohttp.ClientTimeout(total=8)
    async with aiohttp.ClientSession(timeout=timeout, headers={"User-Agent": "BLACK-ARCHIVE-OSINT/0.2"}) as session:
        for service, url in urls.items():
            try:
                async with session.get(url) as response:
                    if service == "GitHub" and response.status == 200:
                        data = await response.json()
                        lines.append(f"✅ GitHub: найден — {data.get('html_url')}")
                    elif service == "GitLab" and response.status == 200:
                        data = await response.json()
                        matches = [x for x in data if x.get("username", "").lower() == username.lower()]
                        if matches:
                            lines.append(f"✅ GitLab: найден — {matches[0].get('web_url')}")
                        else:
                            lines.append("➖ GitLab: точное совпадение не найдено")
                    elif response.status == 404:
                        lines.append(f"➖ {service}: не найден")
                    else:
                        lines.append(f"⚠️ {service}: сервис вернул HTTP {response.status}")
            except Exception:
                lines.append(f"⚠️ {service}: сервис временно недоступен")
    lines += [
        "",
        "Совпадение ника не доказывает, что профили принадлежат одному человеку.",
        "Проверены только GitHub и GitLab."
    ]
    return "\n".join(lines)


@dp.message(CommandStart())
async def start(message: Message):
    user_modes.pop(message.from_user.id, None)
    await message.answer(
        "BLACK.ARCHIVE // v0.2\n"
        "Открытая разведка по публичным техническим источникам.\n\n"
        "Выбери модуль ниже. Результаты придут прямо сюда.",
        reply_markup=MENU,
    )


@dp.message(Command("help"))
async def help_command(message: Message):
    await message.answer(HELP_TEXT, reply_markup=MENU)


@dp.message(F.text == "🔎 Username")
async def username_mode(message: Message):
    user_modes[message.from_user.id] = "username"
    await message.answer("Пришли username без @.")


@dp.message(F.text == "✉️ Email")
async def email_mode(message: Message):
    user_modes[message.from_user.id] = "email"
    await message.answer("Пришли email для проверки формата и MX-записей.")


@dp.message(F.text == "🌐 Домен")
async def domain_mode(message: Message):
    user_modes[message.from_user.id] = "domain"
    await message.answer("Пришли домен, например example.com.")


@dp.message(F.text == "🛰 IP")
async def ip_mode(message: Message):
    user_modes[message.from_user.id] = "ip"
    await message.answer("Пришли публичный IP-адрес.")


@dp.message(F.text == "ℹ️ О боте")
async def about(message: Message):
    await message.answer(
        "BLACK.ARCHIVE v0.2\n"
        "Бот собирает ограниченные публичные технические сведения.\n"
        "Не устанавливает личность человека, не обращается к закрытым базам "
        "и не сохраняет историю запросов."
    )


@dp.message(F.text == "🛡 Правила")
async def rules(message: Message):
    await message.answer(
        "Используй результаты ответственно.\n"
        "Нельзя использовать бота для преследования, доксинга или нарушения приватности.\n"
        "Данные могут быть неполными или устаревшими. Проверяй первоисточники."
    )


@dp.message(F.text)
async def process_query(message: Message):
    mode = user_modes.get(message.from_user.id)
    if not mode:
        await message.answer("Сначала выбери модуль в меню.", reply_markup=MENU)
        return
    user_modes.pop(message.from_user.id, None)
    status = await message.answer("⏳ Проверяю открытые источники…")
    try:
        if mode == "username":
            result = await lookup_username(message.text)
        elif mode == "email":
            result = await lookup_email(message.text)
        elif mode == "domain":
            result = await lookup_domain(clean_domain(message.text))
        elif mode == "ip":
            result = await lookup_ip(message.text)
        else:
            result = "Неизвестный модуль."
        await status.edit_text(result, disable_web_page_preview=True)
    except ValueError as exc:
        await status.edit_text(f"⚠️ {exc}")
    except Exception:
        logging.exception("Lookup failed")
        await status.edit_text("⚠️ Не удалось выполнить проверку. Попробуй позже.")


async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
