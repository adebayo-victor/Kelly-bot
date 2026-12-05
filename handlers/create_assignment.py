from telegram import Update
from telegram.ext import ContextTypes
from services.telegram_service import send_message, send_message_with_buttons
from models.database import get_connection
from models.session import get_session, update_session, clear_session
from datetime import datetime

async def create_assignment_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Start the create assignment flow"""
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    
    # Check if user already has an active session
    session = get_session(user_id)
    if session and session['command'] != 'create_assignment':
        await send_message(
            chat_id,
            "You're currently in another flow. Type /cancel to end it first."
        )
        return
    
    # Create new session
    update_session(user_id, 'create_assignment', 'awaiting_course_code', {})
    
    await send_message(chat_id, "📝 Let's create an assignment.\n\nWhat's the course code? (e.g., CS101)")

async def handle_create_assignment_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle messages during create assignment flow"""
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    text = update.message.text
    
    # Check if user is in create_assignment flow
    session = get_session(user_id)
    if not session or session['command'] != 'create_assignment':
        return
    
    state = session['state']
    data = session['data']
    
    # State machine
    if state == 'awaiting_course_code':
        data['course_code'] = text.upper()
        update_session(user_id, 'create_assignment', 'awaiting_title', data)
        await send_message(chat_id, "✅ Course code saved.\n\nWhat's the assignment title?")
    
    elif state == 'awaiting_title':
        data['title'] = text
        update_session(user_id, 'create_assignment', 'awaiting_description', data)
        await send_message(chat_id, "✅ Title saved.\n\nProvide the assignment description/instructions:")
    
    elif state == 'awaiting_description':
        data['description'] = text
        update_session(user_id, 'create_assignment', 'awaiting_due_date', data)
        await send_message(chat_id, "✅ Description saved.\n\nWhen is the deadline? (YYYY-MM-DD HH:MM)")
    
    elif state == 'awaiting_due_date':
        try:
            due_date = datetime.strptime(text, '%Y-%m-%d %H:%M')
            data['due_date'] = due_date.isoformat()
            update_session(user_id, 'create_assignment', 'awaiting_format', data)
            await send_message(chat_id, "✅ Deadline saved.\n\nWhat file format should students submit? (pdf/docx/zip/any)")
        except ValueError:
            await send_message(chat_id, "❌ Invalid date format. Please use YYYY-MM-DD HH:MM (e.g., 2026-12-20 23:59)")
    
    elif state == 'awaiting_format':
        format_type = text.lower()
        if format_type not in ['pdf', 'docx', 'zip', 'any']:
            await send_message(chat_id, "❌ Invalid format. Choose: pdf, docx, zip, or any")
            return
        
        data['required_format'] = format_type
        update_session(user_id, 'create_assignment', 'confirming', data)
        
        # Show preview
        preview = (
            f"📋 Assignment Preview:\n\n"
            f"Course: {data['course_code']}\n"
            f"Title: {data['title']}\n"
            f"Description: {data['description']}\n"
            f"Due: {data['due_date']}\n"
            f"Format: {data['required_format'].upper()}\n\n"
            f"Create this assignment?"
        )
        
        await send_message_with_buttons(
            chat_id,
            preview,
            [['Confirm', 'Cancel']]
        )
    
    elif state == 'confirming':
        if text.lower() in ['confirm', 'yes', 'y']:
            # Save to database
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO assignments (course_code, title, description, due_date, required_format, created_by)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
            """, (
                data['course_code'],
                data['title'],
                data['description'],
                data['due_date'],
                data['required_format'],
                user_id
            ))
            assignment_id = cursor.fetchone()['id']
            conn.commit()
            cursor.close()
            conn.close()
            
            # Clear session
            clear_session(user_id)
            
            await send_message(chat_id, f"✅ Assignment created successfully! (ID: {assignment_id})")
        
        elif text.lower() in ['cancel', 'no', 'x']:
            clear_session(user_id)
            await send_message(chat_id, "❌ Assignment creation cancelled.")
        
        else:
            await send_message(chat_id, "Please reply with 'Confirm' or 'Cancel'")
