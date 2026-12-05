from telegram import Update
from telegram.ext import ContextTypes
from services.telegram_service import send_message, send_message_with_buttons
from services.cloudinary_service import upload_file
from services.marketplace_service import submit_to_marketplace, get_assignment_by_info
from services.conversion_service import convert_file_if_needed, get_file_extension
from models.database import get_connection
from models.session import get_session, update_session, clear_session

MAX_FILE_SIZE_MB = 10  # 10MB limit

async def submit_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Start the submit assignment flow"""
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    
    # Check if user already has an active session
    session = get_session(user_id)
    if session:
        await send_message(
            chat_id,
            "You're currently in another flow. Type /cancel to end it first."
        )
        return
    
    # Create new session
    update_session(user_id, 'submit', 'awaiting_assignment', {})
    
    await send_message(chat_id, "📤 Which assignment are you submitting?\n\nType /list to see available assignments, or provide the course code and title (e.g., CS101 Midterm Essay)")

async def handle_submit_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle text messages during submit flow"""
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    
    session = get_session(user_id)
    if not session or session['command'] != 'submit':
        return
    
    state = session['state']
    data = session['data']
    
    # State: User provides assignment info
    if state == 'awaiting_assignment':
        text = update.message.text
        
        # Parse "CS101 Midterm Essay" format
        parts = text.split(' ', 1)
        if len(parts) < 2:
            await send_message(chat_id, "❌ Please provide both course code and title.\n\nExample: CS101 Midterm Essay\n\nOr type /list to see available assignments.")
            return
        
        course_code = parts[0].upper()
        title = parts[1]
        
        # Check if assignment exists in database
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, course_code, title, required_format 
            FROM assignments 
            WHERE course_code = %s AND LOWER(title) = LOWER(%s)
        """, (course_code, title))
        assignment = cursor.fetchone()
        cursor.close()
        conn.close()
        
        if not assignment:
            await send_message(chat_id, f"❌ Assignment '{course_code} {title}' not found.\n\nType /list to see available assignments.")
            return
        
        data['assignment_id'] = assignment['id']
        data['course_code'] = assignment['course_code']
        data['title'] = assignment['title']
        data['required_format'] = assignment['required_format']
        data['assignment_info'] = f"{assignment['course_code']} {assignment['title']}"
        
        update_session(user_id, 'submit', 'awaiting_file', data)
        
        format_msg = ""
        if assignment['required_format'] != 'any':
            format_msg = f"\n\n📎 Required format: **{assignment['required_format'].upper()}**"
        
        await send_message(chat_id, f"✅ Assignment found: {data['assignment_info']}{format_msg}\n\nPlease attach your file (max {MAX_FILE_SIZE_MB}MB).")
    
    # State: User confirms or cancels
    elif state == 'confirming':
        text = update.message.text
        
        if text.lower() in ['confirm', 'yes', 'y']:
            # Submit to Marketplace
            submission_id = submit_to_marketplace(
                user_id,
                data['assignment_id'],
                data['file_url']
            )
            
            # Save to local database
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO submissions (assignment_id, student_id, file_url, original_filename)
                VALUES (%s, %s, %s, %s)
                RETURNING id
            """, (data['assignment_id'], user_id, data['file_url'], data['final_filename']))
            local_id = cursor.fetchone()['id']
            conn.commit()
            cursor.close()
            conn.close()
            
            # Clear session
            clear_session(user_id)
            
            await send_message(chat_id, f"✅ Submission successful!\n\nSubmission ID: #{local_id}\nMarketplace ID: #{submission_id}")
        
        elif text.lower() in ['cancel', 'no', 'x']:
            clear_session(user_id)
            await send_message(chat_id, "❌ Submission cancelled.")
        
        else:
            await send_message(chat_id, "Please reply with 'Confirm' or 'Cancel'")

async def handle_submit_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle file uploads during submit flow"""
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    
    session = get_session(user_id)
    if not session or session['command'] != 'submit':
        return
    
    state = session['state']
    data = session['data']
    
    if state != 'awaiting_file':
        await send_message(chat_id, "I'm not expecting a file right now.")
        return
    
    document = update.message.document
    if not document:
        await send_message(chat_id, "❌ Please attach a file.")
        return
    
    # Check file size
    file_size_mb = document.file_size / (1024 * 1024)
    if file_size_mb > MAX_FILE_SIZE_MB:
        await send_message(chat_id, f"❌ File too large ({file_size_mb:.1f}MB). Maximum size is {MAX_FILE_SIZE_MB}MB.")
        return
    
    # Get file extension
    file_ext = get_file_extension(document.file_name)
    required_format = data['required_format']
    
    # Check if conversion is needed
    needs_conversion = False
    if required_format != 'any' and file_ext != required_format:
        needs_conversion = True
    
    # Download file from Telegram
    try:
        file = await context.bot.get_file(document.file_id)
        file_bytes = await file.download_as_bytearray()
    except Exception as e:
        await send_message(chat_id, f"❌ Failed to download file: {str(e)}")
        return
    
    # Convert if needed
    if needs_conversion:
        await send_message(chat_id, f"🔄 Converting {file_ext.upper()} to {required_format.upper()}...")
        
        try:
            converted_bytes, converted_filename = convert_file_if_needed(
                file_bytes,
                document.file_name,
                required_format
            )
            file_bytes = converted_bytes
            final_filename = converted_filename
        except Exception as e:
            await send_message(chat_id, f"❌ Conversion failed: {str(e)}\n\nPlease upload a {required_format.upper()} file directly.")
            return
    else:
        final_filename = document.file_name
    
    # Upload to Cloudinary
    try:
        cloudinary_url = upload_file(file_bytes, final_filename)
    except Exception as e:
        await send_message(chat_id, f"❌ Failed to upload file: {str(e)}")
        return
    
    data['file_url'] = cloudinary_url
    data['original_filename'] = document.file_name
    data['final_filename'] = final_filename
    data['converted'] = needs_conversion
    
    update_session(user_id, 'submit', 'confirming', data)
    
    # Show preview
    preview = f"📋 Submission Preview:\n\n"
    preview += f"Assignment: {data['assignment_info']}\n"
    preview += f"File: {final_filename}\n"
    
    if needs_conversion:
        preview += f"⚠️ Converted from {file_ext.upper()} to {required_format.upper()}\n"
    
    preview += f"\nSubmit this assignment?"
    
    await send_message_with_buttons(
        chat_id,
        preview,
        [['Confirm', 'Cancel']]
    )
