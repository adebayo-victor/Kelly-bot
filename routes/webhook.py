from flask import Blueprint, request, jsonify
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ConversationHandler
from config import TELEGRAM_BOT_TOKEN, TELEGRAM_WEBHOOK_SECRET
from handlers.start import start_command
from handlers.create_assignment import create_assignment_command, handle_create_assignment_message
from handlers.submit_assignment import submit_command, handle_submit_text, handle_submit_document
from handlers.timetable import timetable_command
from handlers.deadlines import deadlines_command
from handlers.cancel import cancel_command
from handlers.help import help_command
from handlers.list_assignments import list_assignments_command

webhook_bp = Blueprint('webhook', __name__)

# Initialize bot application
application = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

# Register command handlers
application.add_handler(CommandHandler('start', start_command))
application.add_handler(CommandHandler('create_assignment', create_assignment_command))
application.add_handler(CommandHandler('submit', submit_command))
application.add_handler(CommandHandler('timetable', timetable_command))
application.add_handler(CommandHandler('deadlines', deadlines_command))
application.add_handler(CommandHandler('cancel', cancel_command))
application.add_handler(CommandHandler('help', help_command))
application.add_handler(CommandHandler('list', list_assignments_command))

# Register message handlers for staged conversations
application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text_message))
application.add_handler(MessageHandler(filters.Document.ALL, handle_document_message))

async def handle_text_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Route text messages to the correct handler based on session state"""
    from models.session import get_session
    
    user_id = update.effective_user.id
    session = get_session(user_id)
    
    if not session:
        # No active session, ignore
        return
    
    if session['command'] == 'create_assignment':
        await handle_create_assignment_message(update, context)
    elif session['command'] == 'submit':
        await handle_submit_text(update, context)

async def handle_document_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Route document messages to the submit handler"""
    from models.session import get_session
    
    user_id = update.effective_user.id
    session = get_session(user_id)
    
    if not session or session['command'] != 'submit':
        await update.message.reply_text("I'm not expecting a file right now. Type /submit to start a submission.")
        return
    
    await handle_submit_document(update, context)

@webhook_bp.route('/webhook', methods=['POST'])
def telegram_webhook():
    """Handle incoming Telegram updates"""
    # Verify secret
    secret = request.headers.get('X-Telegram-Bot-Api-Secret-Token')
    if secret != TELEGRAM_WEBHOOK_SECRET:
        return jsonify({'error': 'unauthorized'}), 401
    
    # Process update
    update_data = request.get_json()
    update = Update.de_json(update_data, application.bot)
    
    # Process asynchronously
    application.process_update(update)
    
    return jsonify({'status': 'ok'}), 200
