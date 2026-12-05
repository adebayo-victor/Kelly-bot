from telegram import Update
from telegram.ext import ContextTypes
from services.telegram_service import send_message
from models.database import get_connection

async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /start command"""
    user = update.effective_user
    chat_id = update.effective_chat.id
    
    # Save user to database
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO users (telegram_user_id, username, first_name)
        VALUES (%s, %s, %s)
        ON CONFLICT (telegram_user_id) DO NOTHING
    """, (user.id, user.username, user.first_name))
    conn.commit()
    cursor.close()
    conn.close()
    
    # Send welcome message
    welcome_text = (
        f"👋 Welcome to Kelly, {user.first_name}!\n\n"
        "I can help you with:\n"
        "• /list - View available assignments\n"
        "• /submit - Submit an assignment\n"
        "• /deadlines - View upcoming deadlines\n"
        "• /create_assignment - Create a new assignment (lecturers)\n"
        "• /help - See all commands\n\n"
        "Type /help to get started!"
    )
    
    await send_message(chat_id, welcome_text)
