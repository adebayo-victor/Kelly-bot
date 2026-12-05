from telegram import Update
from telegram.ext import ContextTypes
from services.telegram_service import send_message

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /help command"""
    chat_id = update.effective_chat.id
    
    help_text = (
        "🤖 **Kelly Bot Commands**\n\n"
        "**For Lecturers:**\n"
        "📝 /create_assignment - Create a new assignment\n\n"
        "**For Students:**\n"
        "📋 /list - View available assignments\n"
        "📤 /submit - Submit an assignment\n"
        "📅 /timetable - View your timetable\n"
        "📋 /deadlines - View upcoming deadlines\n\n"
        "**General:**\n"
        "❌ /cancel - Cancel current operation\n"
        "❓ /help - Show this help message\n\n"
        "**Tips:**\n"
        "• Type /list to see what assignments are available\n"
        "• Files are automatically converted if needed\n"
        "• You can cancel any operation with /cancel"
    )
    
    await send_message(chat_id, help_text)
