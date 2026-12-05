import json
from models.database import get_connection

def get_session(user_id):
    """Get active session for user"""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT * FROM sessions
        WHERE telegram_user_id = %s
        ORDER BY updated_at DESC
        LIMIT 1
    """, (user_id,))
    session = cursor.fetchone()
    cursor.close()
    conn.close()
    
    if session:
        session['data'] = json.loads(session['data']) if isinstance(session['data'], str) else session['data']
    return session

def update_session(user_id, command, state, data):
    """Create or update session"""
    conn = get_connection()
    cursor = conn.cursor()
    
    # Check if session exists
    cursor.execute("""
        SELECT id FROM sessions WHERE telegram_user_id = %s
    """, (user_id,))
    existing = cursor.fetchone()
    
    if existing:
        # Update existing session
        cursor.execute("""
            UPDATE sessions
            SET command = %s, state = %s, data = %s, updated_at = CURRENT_TIMESTAMP
            WHERE telegram_user_id = %s
        """, (command, state, json.dumps(data), user_id))
    else:
        # Create new session
        cursor.execute("""
            INSERT INTO sessions (telegram_user_id, command, state, data)
            VALUES (%s, %s, %s, %s)
        """, (user_id, command, state, json.dumps(data)))
    
    conn.commit()
    cursor.close()
    conn.close()

def clear_session(user_id):
    """Clear user's session"""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        DELETE FROM sessions WHERE telegram_user_id = %s
    """, (user_id,))
    conn.commit()
    cursor.close()
    conn.close()
