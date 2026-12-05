from telegram import Update
from telegram.ext import ContextTypes
from services.telegram_service import send_message

async def timetable_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /timetable command"""
    chat_id = update.effective_chat.id
    
    await send_message(
        chat_id,
        "📅 Timetable feature coming soon.\n\n"
        "For now, use /deadlines to see upcoming assignment due dates."
    )
