import os
import re
import logging
from datetime import datetime, timezone

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties

TOKEN = os.getenv("BOT_TOKEN")
if not TOKEN:
    raise RuntimeError("BOT_TOKEN is not set. Add it as a secret in your hosting dashboard.")

logging.basicConfig(level=logging.INFO)
bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()

menu = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="🔎 Username"), KeyboardButton(text="✉️ Email")],
        [KeyboardButton(text="🌐 Domain"), KeyboardButton(text="🛰 IP")],
        [KeyboardButton(text="📚 About"), KeyboardButton(text="🛡 Privacy")],
    ],
    resize_keyboard=True,
)

PROMPTS = {
    "🔎 Username": "Send a username (without @). I will prepare a checklist for checking public profiles.",
    "✉️ Email": "Send an email address you own or are authorized to assess. This starter version checks its format only.",
    "🌐 Domain": "Send a domain name, for example example.com. I will check its format and prepare public DNS/WHOIS links.",
    "🛰 IP": "Send a public IP address. I will validate its format and provide safe public lookup links.",
}

@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "<b>BLACK.ARCHIVE</b>\n"
        "<code>OPEN SOURCE INTELLIGENCE // v0.1</code>\n\n"
        "Choose a module below. This initial build validates input and creates research starting points; "
        "it does not identify private individuals or access leaked/private databases.",
        reply_markup=menu,
    )

@dp.message(Command("help"))
async def help_cmd(message: Message):
    await message.answer("Use the menu to choose Username, Email, Domain or IP. Send /start to reopen it.")

@dp.message(F.text.in_(list(PROMPTS.keys())))
async def choose_module(message: Message):
    await message.answer(PROMPTS[message.text])
    await message.answer("Tip: do not send passwords, bot tokens, recovery codes or other secrets.")

@dp.message(F.text)
async def handle_input(message: Message):
    raw = message.text.strip()
    if raw.startswith("/"):
        return

    # Username mode is intentionally a public-profile research starter.
    if re.fullmatch(r"@?[A-Za-z0-9._-]{2,32}", raw):
        value = raw.lstrip("@")
        await message.answer(
            f"<b>Username research: <code>{value}</code></b>\n\n"
            "Manual public-source checks:\n"
            f"• <a href=\"https://github.com/sherlock-project/sherlock\">Sherlock</a>\n"
            f"• <a href=\"https://github.com/soxoj/maigret\">Maigret</a>\n"
            f"• <a href=\"https://www.google.com/search?q=%22{value}%22\">Exact-phrase web search</a>\n\n"
            "A matching username is not proof that accounts belong to the same person.",
            disable_web_page_preview=True,
        )
        return

    if re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", raw):
        await message.answer(
            "<b>Email format:</b> looks syntactically valid.\n"
            "For an address you own, check known breach exposure at "
            "<a href=\"https://haveibeenpwned.com/\">Have I Been Pwned</a>.\n"
            "This bot does not test passwords or access private mailbox data.",
            disable_web_page_preview=True,
        )
        return

    domain = raw.lower().removeprefix("https://").removeprefix("http://").split("/")[0]
    if re.fullmatch(r"(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", domain):
        await message.answer(
            f"<b>Domain:</b> <code>{domain}</code>\n\n"
            f"• <a href=\"https://lookup.icann.org/en/lookup?name={domain}\">ICANN lookup</a>\n"
            f"• <a href=\"https://dns.google/resolve?name={domain}&type=A\">Google DNS A record</a>\n"
            f"• <a href=\"https://www.virustotal.com/gui/domain/{domain}\">VirusTotal domain report</a>\n\n"
            "Only assess domains you own or are authorized to investigate.",
            disable_web_page_preview=True,
        )
        return

    await message.answer(
        "I couldn't classify that input. Choose a module from the menu, then send a username, "
        "email, domain or public IP address."
    )

@dp.message(F.text == "📚 About")
async def about(message: Message):
    await message.answer(
        "<b>BLACK.ARCHIVE v0.1</b>\n"
        "A starter bot for lawful open-source research. Results are leads, not identity verification."
    )

@dp.message(F.text == "🛡 Privacy")
async def privacy(message: Message):
    await message.answer(
        "Privacy rules:\n"
        "• Do not submit passwords, tokens or recovery codes.\n"
        "• Use only public sources and data you are authorized to assess.\n"
        "• Do not use results to harass, dox or expose private information."
    )

async def main():
    await dp.start_polling(bot)

if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
