from telegram import ReplyKeyboardMarkup
from config import TELEGRAM_BOT_TOKEN
from telegram import Bot

bot = Bot(token=TELEGRAM_BOT_TOKEN)

async def send_message(chat_id, text):
    """Send a text message"""
    await bot.send_message(chat_id=chat_id, text=text, parse_mode='Markdown')

async def send_message_with_buttons(chat_id, text, buttons):
    """Send a message with reply buttons"""
    keyboard = ReplyKeyboardMarkup(buttons, one_time_keyboard=True, resize_keyboard=True)
    await bot.send_message(chat_id=chat_id, text=text, reply_markup=keyboard, parse_mode='Markdown')
