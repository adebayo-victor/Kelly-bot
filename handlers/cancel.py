from telegram import Update
from telegram.ext import ContextTypes
from services.telegram_service import send_message
from models.session import clear_session

async def cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /cancel command"""
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    
    clear_session(user_id)
    
    await send_message(chat_id, "❌ Operation cancelled. What else can I help with?")
