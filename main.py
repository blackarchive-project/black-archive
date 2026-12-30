import asyncio
import ipaddress
import logging
import os
import re
from urllib.parse import quote

import aiohttp
import dns.resolver
import phonenumbers
from phonenumbers import carrier, geocoder, number_type, PhoneNumberType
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
        [KeyboardButton(text="🔎 Поиск username"), KeyboardButton(text="📱 Поиск телефона")],
        [KeyboardButton(text="✉️ Проверка email"), KeyboardButton(text="🌐 Проверка домена")],
        [KeyboardButton(text="🛰 Проверка IP"), KeyboardButton(text="📚 О боте")],
        [KeyboardButton(text="🛡 Правила и приватность")],
    ],
    resize_keyboard=True,
    input_field_placeholder="Выбери модуль BLACK.ARCHIVE",
)

HELP_TEXT = (
    "BLACK.ARCHIVE // СПРАВКА\n\n"
    "🔎 Username — поиск точных совпадений в публичных GitHub и GitLab.\n"
    "📱 Телефон — проверка международного формата, страны, региона и справочных данных нумерации.\n"
    "✉️ Email — формат адреса и MX-записи домена.\n"
    "🌐 Домен — DNS и публичные RDAP-сведения.\n"
    "🛰 IP — общедоступная информация о публичном IP.\n\n"
    "Совпадения не доказывают личность или принадлежность аккаунтов одному человеку."
)

# Храним только выбранный режим до следующего сообщения; историю запросов не сохраняем.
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


def lookup_phone(value: str):
    raw = value.strip()
    if len(raw) > 40:
        raise ValueError("Слишком длинный ввод. Пришли один номер телефона.")
    # Если номер введён без международного префикса, трактуем его как российский.
    default_region = None if raw.startswith("+") or raw.startswith("00") else "RU"
    normalized_input = "+" + raw[2:] if raw.startswith("00") else raw
    try:
        parsed = phonenumbers.parse(normalized_input, default_region)
    except phonenumbers.NumberParseException:
        raise ValueError("Не получилось распознать номер. Попробуй формат +7 999 123-45-67.")

    if not phonenumbers.is_possible_number(parsed):
        raise ValueError("Номер не подходит по длине или структуре для выбранной страны.")
    if not phonenumbers.is_valid_number(parsed):
        raise ValueError("Номер похож на телефонный, но не проходит проверку плана нумерации.")

    region_code = phonenumbers.region_code_for_number(parsed)
    country_name = geocoder.country_name_for_number(parsed, "ru") or region_code or "Не определена"
    area = geocoder.description_for_number(parsed, "ru") or "Не определяется по справочнику"
    intl = phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.INTERNATIONAL)
    national = phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.NATIONAL)
    e164 = phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)

    kind = number_type(parsed)
    kind_names = {
        PhoneNumberType.MOBILE: "Мобильный",
        PhoneNumberType.FIXED_LINE: "Стационарный",
        PhoneNumberType.FIXED_LINE_OR_MOBILE: "Стационарный / мобильный",
        PhoneNumberType.TOLL_FREE: "Бесплатный номер",
        PhoneNumberType.PREMIUM_RATE: "Платный сервисный номер",
        PhoneNumberType.SHARED_COST: "Совместная тарификация",
        PhoneNumberType.VOIP: "VoIP",
        PhoneNumberType.PERSONAL_NUMBER: "Персональный номер",
        PhoneNumberType.PAGER: "Пейджер",
        PhoneNumberType.UAN: "Универсальный номер",
        PhoneNumberType.VOICEMAIL: "Голосовая почта",
    }
    kind_text = kind_names.get(kind, "Тип не определён")
    carrier_name = carrier.name_for_number(parsed, "ru")
    carrier_text = carrier_name if carrier_name else "Нет надёжных справочных данных"

    return (
        "📱 ПРОВЕРКА НОМЕРА\n\n"
        f"Международный формат: {intl}\n"
        f"Национальный формат: {national}\n"
        f"E.164: {e164}\n\n"
        f"Страна: {country_name}\n"
        f"Регион / зона: {area}\n"
        f"Тип номера: {kind_text}\n"
        f"Справочник оператора: {carrier_text}\n\n"
        "⚠️ Справочник может быть неполным или устаревшим. Из-за переноса номера он не гарантирует текущего оператора.\n"
        "Проверка не раскрывает владельца, адрес, местоположение или другие частные сведения.\n"
        "Источник: открытые метаданные плана нумерации libphonenumber."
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
        "Формат: корректный\n"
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
    async with aiohttp.ClientSession(timeout=timeout, headers={"User-Agent": "BLACK-ARCHIVE-OSINT/0.3"}) as session:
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
    lines += ["", "Совпадение ника не доказывает, что профили принадлежат одному человеку.", "Проверены только GitHub и GitLab."]
    return "\n".join(lines)


@dp.message(CommandStart())
async def start(message: Message):
    user_modes.pop(message.from_user.id, None)
    await message.answer(
        "BLACK.ARCHIVE // v0.3\n"
        "ОТКРЫТЫЕ ИСТОЧНИКИ // OSINT\n\n"
        "Выбери раздел. Результаты проверок будут показаны прямо здесь.",
        reply_markup=MENU,
    )


@dp.message(Command("help"))
async def help_command(message: Message):
    await message.answer(HELP_TEXT, reply_markup=MENU)


@dp.message(F.text == "🔎 Поиск username")
async def username_mode(message: Message):
    user_modes[message.from_user.id] = "username"
    await message.answer("🔎 Пришли username без @. Проверю точные совпадения в публичных GitHub и GitLab.")


@dp.message(F.text == "📱 Поиск телефона")
async def phone_mode(message: Message):
    user_modes[message.from_user.id] = "phone"
    await message.answer(
        "📱 Пришли номер телефона.\n\n"
        "Поддерживаются российские номера и международный формат.\n"
        "Примеры: +7 999 123-45-67 или +370 600 12345.\n\n"
        "Покажу формат, страну, региональную зону и справочные данные нумерации — не личность владельца."
    )


@dp.message(F.text == "✉️ Проверка email")
async def email_mode(message: Message):
    user_modes[message.from_user.id] = "email"
    await message.answer("✉️ Пришли email для проверки формата и MX-записей домена.")


@dp.message(F.text == "🌐 Проверка домена")
async def domain_mode(message: Message):
    user_modes[message.from_user.id] = "domain"
    await message.answer("🌐 Пришли домен, например example.com.")


@dp.message(F.text == "🛰 Проверка IP")
async def ip_mode(message: Message):
    user_modes[message.from_user.id] = "ip"
    await message.answer("🛰 Пришли публичный IP-адрес.")


@dp.message(F.text == "📚 О боте")
async def about(message: Message):
    await message.answer(
        "BLACK.ARCHIVE v0.3\n\n"
        "Инструмент для проверки открытых технических данных: публичных профилей, телефонного плана нумерации, DNS, RDAP и IP-метаданных.\n\n"
        "Бот не устанавливает личность частных лиц, не ищет домашние адреса и не использует утечки или закрытые базы. История запросов не сохраняется."
    )


@dp.message(F.text == "🛡 Правила и приватность")
async def rules(message: Message):
    await message.answer(
        "🛡 ПРАВИЛА И ПРИВАТНОСТЬ\n\n"
        "• Используй результаты ответственно.\n"
        "• Не применяй бот для преследования, доксинга или нарушения приватности.\n"
        "• Бот не ищет владельцев телефонных номеров и не раскрывает частные данные.\n"
        "• Проверки могут быть неполными или устаревшими.\n"
        "• Запросы не сохраняются в собственной базе бота."
    )


@dp.message(F.text)
async def process_query(message: Message):
    mode = user_modes.get(message.from_user.id)
    if not mode:
        await message.answer("Сначала выбери раздел в меню.", reply_markup=MENU)
        return
    user_modes.pop(message.from_user.id, None)
    status = await message.answer("⏳ Проверяю открытые источники и справочники…")
    try:
        if mode == "username":
            result = await lookup_username(message.text)
        elif mode == "phone":
            result = lookup_phone(message.text)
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
