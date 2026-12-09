import os
import datetime
import requests
import psycopg2
from flask import Flask, render_template_string, request, jsonify, redirect, url_for
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
ENV_ADMIN_ID = os.getenv("TELEGRAM_ADMIN_ID")
RAW_VERCEL_URL = os.getenv("RAW_VERCEL_URL", "")
DATABASE_URL = os.getenv("DATABASE_URL")

if RAW_VERCEL_URL:
    BASE_URL = RAW_VERCEL_URL if RAW_VERCEL_URL.startswith("http") else f"https://{RAW_VERCEL_URL}"
    WEBHOOK_URL = f"{BASE_URL.rstrip('/')}/webhook"
else:
    WEBHOOK_URL = "Not configured (Missing VERCEL_URL)"

def get_db_connection():
    if not DATABASE_URL:
        return None
    try:
        conn = psycopg2.connect(DATABASE_URL, sslmode='require')
        return conn
    except Exception as e:
        print(f"❌ Database Connection Error: {e}")
        return None

def init_db():
    conn = get_db_connection()
    if conn:
        try:
            cur = conn.cursor()
            cur.execute("""
                CREATE TABLE IF NOT EXISTS telegram_messages (
                    id SERIAL PRIMARY KEY,
                    timestamp VARCHAR(20),
                    user_id BIGINT,
                    name VARCHAR(100),
                    username VARCHAR(100),
                    text TEXT
                );
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS assignments (
                    id SERIAL PRIMARY KEY,
                    assignment_code VARCHAR(30) UNIQUE NOT NULL, 
                    title TEXT NOT NULL,
                    content TEXT,                        
                    submission_format VARCHAR(20) NOT NULL,      
                    filter_tag VARCHAR(50) NOT NULL,             
                    deadline TIMESTAMP NOT NULL,                 
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS submissions (
                    id SERIAL PRIMARY KEY,
                    assignment_code VARCHAR(30) REFERENCES assignments(assignment_code),
                    student_id BIGINT NOT NULL,
                    student_name VARCHAR(100),
                    file_info TEXT,
                    submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS admin_id (
                    id SERIAL PRIMARY KEY,
                    telegram_user_id BIGINT UNIQUE,
                    name VARCHAR(100),
                    added_at VARCHAR(20)
                );
            """)
            conn.commit()
            cur.close()
            conn.close()
            print("✅ All DB tables verified/created successfully.")
        except Exception as e:
            print(f"❌ Table Init Error: {e}")

def auto_set_webhook():
    if BOT_TOKEN and RAW_VERCEL_URL and "Not configured" not in WEBHOOK_URL:
        try:
            api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/setWebhook"
            requests.get(api_url, params={"url": WEBHOOK_URL}, timeout=5)
            print("✅ Webhook automatically registered successfully!")
        except Exception as e:
            print(f"❌ Webhook auto-register error: {e}")

init_db()
auto_set_webhook()

def is_user_admin(user_id):
    if not user_id:
        return False
    if ENV_ADMIN_ID and str(user_id) == str(ENV_ADMIN_ID):
        return True
    
    conn = get_db_connection()
    if conn:
        try:
            cur = conn.cursor()
            cur.execute("SELECT id FROM admin_id WHERE telegram_user_id = %s;", (user_id,))
            res = cur.fetchone()
            cur.close()
            conn.close()
            if res:
                return True
        except Exception as e:
            print(f"❌ Admin check error: {e}")
    return False

def check_system_health():
    health = {"db_status": "Disconnected 🔴", "bot_status": "Disconnected 🔴"}
    try:
        conn = get_db_connection()
        if conn:
            cur = conn.cursor()
            cur.execute("SELECT 1;")
            cur.close()
            conn.close()
            health["db_status"] = "Connected 🟢 (Operational)"
    except Exception:
        pass

    if BOT_TOKEN:
        try:
            response = requests.get(f"https://api.telegram.org/bot{BOT_TOKEN}/getMe", timeout=5)
            data = response.json()
            if data.get("ok"):
                bot_info = data.get("result", {})
                health["bot_status"] = "Connected 🟢"
                health["bot_username"] = bot_info.get("username")
        except Exception:
            pass
    return health

def send_telegram_message(chat_id, text):
    if BOT_TOKEN and chat_id:
        try:
            url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
            requests.post(url, json={"chat_id": chat_id, "text": text}, timeout=5)
        except Exception as e:
            print(f"❌ Send message error: {e}")

DASHBOARD_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Assignment Bot Dashboard</title>
    <style>
        body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #f4f7f6; margin: 0; padding: 20px; color: #333; }
        .container { max-width: 1000px; margin: auto; background: white; padding: 25px; border-radius: 8px; box-shadow: 0 4px 6px rgba(0,0,0,0.1); }
        h1 { color: #0088cc; font-size: 24px; margin-top: 0; }
        .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 15px; margin-bottom: 20px; }
        .card { background: #f8f9fa; border: 1px solid #e9ecef; border-radius: 6px; padding: 15px; }
        .card h3 { margin-top: 0; font-size: 15px; color: #495057; border-bottom: 1px solid #dee2e6; padding-bottom: 8px; }
        .card p { font-size: 13px; margin: 6px 0; }
        .admin-box { background: #e8f4fd; border: 1px solid #b6e0fe; border-radius: 6px; padding: 15px; margin-bottom: 20px; border-left: 4px solid #0088cc; }
        .admin-box select { padding: 8px; margin: 5px 10px 5px 0; border: 1px solid #ccc; border-radius: 4px; width: 320px; font-family: inherit; }
        .admin-box button { background: #0088cc; color: white; border: none; padding: 9px 15px; border-radius: 4px; cursor: pointer; font-weight: bold; }
        table { width: 100%; border-collapse: collapse; margin-top: 10px; }
        th, td { padding: 12px; text-align: left; border-bottom: 1px solid #ddd; font-size: 14px; }
        th { background-color: #f8f9fa; }
        tr:hover { background-color: #f1f1f1; }
        .no-msg { text-align: center; color: #888; padding: 20px; }
    </style>
    <meta http-equiv="refresh" content="15">
</head>
<body>
    <div class="container">
        <h1>🤖 Assignment Bot Dashboard</h1>
        
        <div class="grid">
            <div class="card">
                <h3>🗄️ Database Status</h3>
                <p><b>State:</b> {{ health.db_status }}</p>
            </div>
            <div class="card">
                <h3>🤖 Telegram API</h3>
                <p><b>State:</b> {{ health.bot_status }}</p>
            </div>
        </div>

        <!-- DROPDOWN PROMOTE ADMIN PANEL -->
        <div class="admin-box">
            <h3>👑 Promote User to Admin</h3>
            <form action="/promote" method="POST">
                <select name="telegram_user_id" required>
                    <option value="" disabled selected>-- Select a user who has messaged the bot --</option>
                    {% for user in known_users %}
                        <option value="{{ user[0] }}">{{ user[1] }} (ID: {{ user[0] }}, @{{ user[2] }})</option>
                    {% endfor %}
                </select>
                <button type="submit">Promote Selected User 🛡️</button>
            </form>
            
            <h4 style="margin: 15px 0 5px 0;">Current Database Admins:</h4>
            <ul>
                {% if admins %}
                    {% for adm in admins %}
                        <li><b>{{ adm[2] }}</b> (ID: <code>{{ adm[1] }}</code>) added on {{ adm[3] }}</li>
                    {% endfor %}
                {% else %}
                    <li>No extra database admins found (Env fallback active).</li>
                {% endif %}
            </ul>
        </div>

        <h3>📚 Active Assignments</h3>
        <table>
            <thead>
                <tr>
                    <th>Code</th>
                    <th>Title</th>
                    <th>Format</th>
                    <th>Filter Tag</th>
                    <th>Deadline</th>
                </tr>
            </thead>
            <tbody>
                {% if assignments %}
                    {% for asm in assignments %}
                    <tr>
                        <td><code>{{ asm[1] }}</code></td>
                        <td><b>{{ asm[2] }}</b></td>
                        <td>{{ asm[4] }}</td>
                        <td>{{ asm[5] }}</td>
                        <td>{{ asm[6] }}</td>
                    </tr>
                    {% endfor %}
                {% else %}
                    <tr><td colspan="5" class="no-msg">No assignments created yet.</td></tr>
                {% endif %}
            </tbody>
        </table>
    </div>
</body>
</html>
"""

@app.route("/", methods=["GET"])
def dashboard():
    health_data = check_system_health()
    assignments = []
    admins = []
    known_users = []
    
    conn = get_db_connection()
    if conn:
        try:
            cur = conn.cursor()
            # Get active assignments
            cur.execute("SELECT id, assignment_code, title, content, submission_format, filter_tag, deadline FROM assignments ORDER BY id DESC;")
            assignments = cur.fetchall()
            
            # Get existing platform admins
            cur.execute("SELECT id, telegram_user_id, name, added_at FROM admin_id ORDER BY id DESC;")
            admins = cur.fetchall()
            
            # Get unique users who have ever messaged the bot (DISTINCT user_id)
            # Get unique users ordered by their latest activity
            cur.execute("""
                SELECT user_id, name, username 
                FROM (
                    SELECT user_id, name, username, 
                           ROW_NUMBER() OVER(PARTITION BY user_id ORDER BY id DESC) as rn
                    FROM telegram_messages
                ) t 
                WHERE rn = 1;
            """)
            known_users = cur.fetchall()
            
            cur.close()
            conn.close()
        except Exception as e:
            print(f"❌ DB fetch error: {e}")

    return render_template_string(
        DASHBOARD_TEMPLATE, 
        assignments=assignments,
        admins=admins,
        known_users=known_users,
        health=health_data
    )

@app.route("/promote", methods=["POST"])
def promote_admin():
    """Promotes selected user ID from dropdown and handles their name mapping."""
    tg_id = request.form.get("telegram_user_id")
    timestamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    resolved_name = "Platform Admin"

    if tg_id:
        conn = get_db_connection()
        if conn:
            try:
                cur = conn.cursor()
                # Find their name from message history
                cur.execute("SELECT name FROM telegram_messages WHERE user_id = %s LIMIT 1;", (tg_id,))
                row = cur.fetchone()
                if row and row[0]:
                    resolved_name = row[0]
                
                # Insert into admin table
                cur.execute(
                    "INSERT INTO admin_id (telegram_user_id, name, added_at) VALUES (%s, %s, %s) ON CONFLICT (telegram_user_id) DO NOTHING;",
                    (tg_id, resolved_name, timestamp)
                )
                conn.commit()
                cur.close()
                conn.close()
                
                send_telegram_message(tg_id, f"🎉 Hello {resolved_name}, you have been promoted to an Administrator!")
            except Exception as e:
                print(f"❌ Promote admin error: {e}")

    return redirect(url_for("dashboard"))

@app.route("/webhook", methods=["POST"])
def telegram_webhook():
    data = request.get_json(silent=True)

    if data and "message" in data:
        message = data["message"]
        user = message.get("from", {})
        chat_id = message.get("chat", {}).get("id")
        
        user_id = user.get("id")
        first_name = user.get("first_name", "Unknown")
        username = user.get("username", "no_username")
        text = message.get("text", "").strip()
        timestamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        conn = get_db_connection()
        if conn:
            try:
                cur = conn.cursor()
                cur.execute(
                    "INSERT INTO telegram_messages (timestamp, user_id, name, username, text) VALUES (%s, %s, %s, %s, %s);",
                    (timestamp, user_id, first_name, username, text or "[Media]")
                )
                conn.commit()
                cur.close()
                conn.close()
            except Exception as e:
                print(f"❌ DB Log Error: {e}")

        if text.startswith("assignment create/"):
            if not is_user_admin(user_id):
                send_telegram_message(chat_id, "❌ Unauthorized: Only registered administrators can create assignments.")
            else:
                try:
                    payload = text.replace("assignment create/", "", 1)
                    parts = payload.split("/")
                    
                    if len(parts) == 5:
                        title = parts[0].strip()
                        content = parts[1].strip()
                        sub_format = parts[2].strip().upper()
                        filter_tag = parts[3].strip()
                        deadline = parts[4].strip()

                        import random
                        code = f"{filter_tag[:3].upper()}-{random.randint(1000, 9999)}"

                        conn = get_db_connection()
                        if conn:
                            cur = conn.cursor()
                            cur.execute(
                                "INSERT INTO assignments (assignment_code, title, content, submission_format, filter_tag, deadline) VALUES (%s, %s, %s, %s, %s, %s);",
                                (code, title, content, sub_format, filter_tag, deadline)
                            )
                            conn.commit()
                            cur.close()
                            conn.close()
                            
                            success_text = (
                                f"✅ Assignment Created Successfully!\n\n"
                                f"📌 Code: `{code}`\n"
                                f"🏷️ Title: {title}\n"
                                f"📝 Content: {content}\n"
                                f"📁 Format: {sub_format}\n"
                                f"🔍 Filter: {filter_tag}\n"
                                f"⏳ Deadline: {deadline}"
                            )
                            send_telegram_message(chat_id, success_text)
                    else:
                        send_telegram_message(chat_id, "⚠️ Incorrect format structure.\nUse:\n`assignment create/title/content/format/filter/deadline`")
                except Exception as e:
                    send_telegram_message(chat_id, f"❌ Error processing assignment creation: {e}")

        elif text.startswith("assignment/") and not text.startswith("assignment create/"):
            try:
                search_filter = text.replace("assignment/", "", 1).strip()
                
                conn = get_db_connection()
                if conn:
                    cur = conn.cursor()
                    cur.execute(
                        "SELECT assignment_code, title, content, submission_format, deadline FROM assignments WHERE filter_tag ILIKE %s ORDER BY id DESC;",
                        (f"%{search_filter}%",)
                    )
                    matches = cur.fetchall()
                    cur.close()
                    conn.close()

                    if matches:
                        response_msg = f"🔍 Found {len(matches)} assignment(s) for filter: *{search_filter}*\n\n"
                        for m in matches:
                            response_msg += f"📌 Code: `{m[0]}`\n🏷️ Title: {m[1]}\n📝 Content: {m[2]}\n📁 Format: {m[3]}\n⏳ Deadline: {m[4]}\n------------------\n"
                        send_telegram_message(chat_id, response_msg)
                    else:
                        send_telegram_message(chat_id, f"ℹ️ No assignments found matching filter: `{search_filter}`")
            except Exception as e:
                send_telegram_message(chat_id, f"❌ Search error: {e}")

        elif text == "/start":
            send_telegram_message(chat_id, "Welcome! 🎓\n- To search for assignments, type: `assignment/YourFilter`")

    return jsonify({"status": "ok"}), 200

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
