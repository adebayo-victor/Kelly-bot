from telegram import Update
from telegram.ext import ContextTypes
from services.telegram_service import send_message
from models.database import get_connection
from datetime import datetime

async def deadlines_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /deadlines command"""
    chat_id = update.effective_chat.id
    
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT course_code, title, due_date, required_format
        FROM assignments
        WHERE due_date > NOW()
        ORDER BY due_date ASC
        LIMIT 10
    """)
    deadlines = cursor.fetchall()
    cursor.close()
    conn.close()
    
    if not deadlines:
        await send_message(chat_id, "📋 No upcoming deadlines.")
        return
    
    deadlines_text = "📋 Upcoming Deadlines:\n\n"
    for item in deadlines:
        due_date = item['due_date']
        if isinstance(due_date, str):
            due_date = datetime.fromisoformat(due_date)
        due_str = due_date.strftime('%b %d, %Y at %H:%M')
        
        deadlines_text += f"• **{item['course_code']}** - {item['title']}\n"
        deadlines_text += f"  Due: {due_str}\n"
        if item['required_format'] != 'any':
            deadlines_text += f"  Format: {item['required_format'].upper()}\n"
        deadlines_text += "\n"
    
    await send_message(chat_id, deadlines_text)
