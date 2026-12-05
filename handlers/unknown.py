from telegram import Update
from telegram.ext import ContextTypes
from services.telegram_service import send_message

async def unknown_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle unknown messages"""
    chat_id = update.effective_chat.id
    await send_message(chat_id, "I don't understand that. Type /help to see what I can do.")
