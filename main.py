import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Dict, Any

from aiogram import Bot, Dispatcher
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart
from aiogram.types import (
    Message,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    CallbackQuery,
)
from aiogram.fsm.state import StatesGroup, State
from aiogram.fsm.context import FSMContext
from dotenv import load_dotenv

# Load env
load_dotenv()

BOT_TOKEN = os.getenv("TOKEN")
CHANNEL_ID = int(os.getenv("CHANNEL_ID", "-1002882832281"))

# Polling does NOT need WEBHOOK_URL / WEBHOOK_PATH
# If you still have WEBHOOK_URL in env, it's fine — but we won't use it.

DATA_DIR = Path(".")
VOTES_FILE = DATA_DIR / "votes.json"
SUGGESTIONS_FILE = DATA_DIR / "suggestions.json"

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

if not BOT_TOKEN:
    logger.error("TOKEN topilmadi")
    raise SystemExit

# Create bot and dispatcher
bot = Bot(token=BOT_TOKEN, parse_mode=ParseMode.HTML)
dp = Dispatcher()

votes: Dict[int, Dict[str, set]] = {}
user_suggestions: Dict[int, Dict[str, Any]] = {}

DATA_LOCK = asyncio.Lock()

def safe_load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default

def load_data():
    raw_votes = safe_load_json(VOTES_FILE, {})
    loaded_votes = {}
    for k, v in raw_votes.items():
        try:
            loaded_votes[int(k)] = {
                "like": set(v.get("like", [])),
                "dislike": set(v.get("dislike", []))
            }
        except Exception:
            continue

    raw_sug = safe_load_json(SUGGESTIONS_FILE, {})
    loaded_suggestions = {}
    for k, v in raw_sug.items():
        try:
            loaded_suggestions[int(k)] = v
        except Exception:
            continue

    return loaded_votes, loaded_suggestions

votes, user_suggestions = load_data()

async def save_data():
    async with DATA_LOCK:
        try:
            with open(VOTES_FILE, "w", encoding="utf-8") as f:
                json.dump({str(k): {"like": list(v["like"]), "dislike": list(v["dislike"])}
                           for k, v in votes.items()}, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.exception("Votes saqlashda xato: %s", e)

        try:
            with open(SUGGESTIONS_FILE, "w", encoding="utf-8") as f:
                json.dump({str(k): v for k, v in user_suggestions.items()}, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.exception("Suggestions saqlashda xato: %s", e)

# --- States and keybaords ---
class SuggestionStates(StatesGroup):
    writing = State()
    editing = State()

def manage_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="✏ Tahrirlash", callback_data="edit"),
            InlineKeyboardButton(text="🗑 O‘chirish", callback_data="delete")
        ],
        [
            InlineKeyboardButton(text="➕ Yangi tavsiya", callback_data="new")
        ]
    ])

def vote_keyboard(likes, dislikes, msg_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=f"👍 {likes}", callback_data=f"vote:like:{msg_id}"),
            InlineKeyboardButton(text=f"👎 {dislikes}", callback_data=f"vote:dislike:{msg_id}")
        ]
    ])

# --- Handlers ---
@dp.message(CommandStart())
async def start_handler(message: Message, state: FSMContext):
    await message.answer(
        f"👋 Salom, <b>{message.from_user.first_name}</b>!\n"
        "Tavsiyangizni yozing:"
    )
    await state.set_state(SuggestionStates.writing)

@dp.message(SuggestionStates.writing)
async def writing_state(message: Message, state: FSMContext):
    advice = (message.text or "").strip()
    if not advice:
        await message.answer("❗ Matn bo‘sh bo‘lmasin.")
        return

    try:
        sent = await bot.send_message(
            chat_id=CHANNEL_ID,
            text=f"✍ <b>Tavsiya:</b>\n\n{advice}",
            reply_markup=vote_keyboard(0, 0, 0)
        )
    except Exception as e:
        logger.exception("Channelga yuborishda xato: %s", e)
        await message.answer("❌ Tavsiyani kanalga yubora olmadim. CHANNEL_ID to'g'ri ekanligini tekshiring.")
        return

    votes[sent.message_id] = {"like": set(), "dislike": set()}
    try:
        await bot.edit_message_reply_markup(
            chat_id=CHANNEL_ID,
            message_id=sent.message_id,
            reply_markup=vote_keyboard(0, 0, sent.message_id)
        )
    except Exception:
        # ba'zan edit qilishga ruxsat bo'lmasligi mumkin, lekin asosiy xabar yuborilgan
        pass

    user_suggestions[message.from_user.id] = {"msg_id": sent.message_id, "text": advice}
    await save_data()

    await message.answer("✅ Yuborildi!", reply_markup=manage_keyboard())
    await state.clear()

@dp.callback_query()
async def callback_handler(callback: CallbackQuery, state: FSMContext):
    data = callback.data or ""
    user_id = callback.from_user.id

    if data.startswith("vote:"):
        try:
            _, vtype, msg_id_s = data.split(":")
            msg_id = int(msg_id_s)
        except Exception:
            await callback.answer("❌ Noto'g'ri vote request")
            return

        if msg_id not in votes:
            await callback.answer("❌ Ovoz uchun xabar topilmadi")
            return

        if user_id in votes[msg_id]["like"] or user_id in votes[msg_id]["dislike"]:
            await callback.answer("❌ Allaqachon ovoz bergansiz")
            return

        votes[msg_id][vtype].add(user_id)
        await save_data()

        await callback.answer("✅ Ovoz qabul qilindi")

        try:
            await bot.edit_message_reply_markup(
                chat_id=CHANNEL_ID,
                message_id=msg_id,
                reply_markup=vote_keyboard(
                    len(votes[msg_id]["like"]),
                    len(votes[msg_id]["dislike"]),
                    msg_id
                )
            )
        except Exception:
            pass
        return

    if data == "new":
        await bot.send_message(user_id, "➕ Yangi tavsiyani yozing:")
        await state.set_state(SuggestionStates.writing)
        return

    if user_id not in user_suggestions:
        await callback.answer("❌ Sizda faol tavsiya yo‘q!")
        return

    if data == "edit":
        await bot.send_message(user_id, "✏ Yangi matnni kiriting:")
        await state.set_state(SuggestionStates.editing)
        return

    if data == "delete":
        msg_id = user_suggestions[user_id]["msg_id"]
        try:
            await bot.delete_message(chat_id=CHANNEL_ID, message_id=msg_id)
        except Exception:
            pass

        user_suggestions.pop(user_id, None)
        votes.pop(msg_id, None)
        await save_data()

        await bot.send_message(user_id, "🗑 O‘chirildi. Yangi tavsiya uchun /start")
        return

@dp.message(SuggestionStates.editing)
async def editing_state(message: Message, state: FSMContext):
    new_text = (message.text or "").strip()
    user_id = message.from_user.id

    if user_id not in user_suggestions:
        await message.answer("❌ Tavsiya topilmadi.")
        return

    msg_id = user_suggestions[user_id]["msg_id"]

    try:
        await bot.edit_message_text(
            chat_id=CHANNEL_ID,
            message_id=msg_id,
            text=f"✍ <b>Tavsiya:</b>\n\n{new_text}",
            reply_markup=vote_keyboard(
                len(votes.get(msg_id, {}).get("like", [])),
                len(votes.get(msg_id, {}).get("dislike", [])),
                msg_id
            )
        )
    except Exception:
        pass

    user_suggestions[user_id]["text"] = new_text
    await save_data()

    await message.answer("✅ Yangilandi!", reply_markup=manage_keyboard())
    await state.clear()

# ==========================
#       POLLING RUNNER
# ==========================
async def main():
    logger.info("Bot pollingni boshlamoqda...")
    # start polling vaqti kelganida, dp.start_polling botni bloklaydi
    try:
        await dp.start_polling(bot)
    except (KeyboardInterrupt, SystemExit):
        logger.info("Stop signal olindi")
    except Exception as e:
        logger.exception("Pollingda xato: %s", e)
    finally:
        # Deployda tozalash va ma'lumotlarni saqlash
        await save_data()
        try:
            await bot.session.close()
        except Exception:
            pass
        logger.info("Bot to'xtadi va ma'lumotlar saqlandi")

if __name__ == "__main__":
    asyncio.run(main())
