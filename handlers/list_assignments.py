from telegram import Update
from telegram.ext import ContextTypes
from services.telegram_service import send_message
from models.database import get_connection
from datetime import datetime

async def list_assignments_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /list command - show available assignments"""
    chat_id = update.effective_chat.id
    
    conn = get_connection()
    cursor = conn.cursor()
    
    # Get all assignments that haven't passed their due date
    cursor.execute("""
        SELECT id, course_code, title, due_date, required_format
        FROM assignments
        WHERE due_date > NOW()
        ORDER BY due_date ASC
        LIMIT 10
    """)
    assignments = cursor.fetchall()
    
    cursor.close()
    conn.close()
    
    if not assignments:
        await send_message(chat_id, "📋 No upcoming assignments found.")
        return
    
    # Format assignments
    list_text = "📋 Available Assignments:\n\n"
    
    for assignment in assignments:
        due_date = assignment['due_date']
        if isinstance(due_date, str):
            due_date = datetime.fromisoformat(due_date)
        
        # Format due date nicely
        due_str = due_date.strftime('%b %d, %Y at %H:%M')
        
        list_text += f"**{assignment['course_code']} - {assignment['title']}**\n"
        list_text += f"  Due: {due_str}\n"
        
        if assignment['required_format'] != 'any':
            list_text += f"  Format: {assignment['required_format'].upper()}\n"
        
        list_text += "\n"
    
    list_text += "To submit, type: /submit\nThen provide the course code and title."
    
    await send_message(chat_id, list_text)
