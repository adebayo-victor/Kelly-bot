import os
import datetime
import requests
import psycopg2
from flask import Flask, render_template_string, request, jsonify, redirect, url_for
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
ADMIN_ID = os.getenv("TELEGRAM_ADMIN_ID")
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
    """Initializes all required database tables (messages, assignments, submissions, admin_id) on startup."""
    conn = get_db_connection()
    if conn:
        try:
            cur = conn.cursor()
            
            # 1. Telegram Messages Table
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
            
            # 2. Upgraded Assignments Table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS assignments (
                    id SERIAL PRIMARY KEY,
                    assignment_code VARCHAR(30) UNIQUE NOT NULL, 
                    title TEXT NOT NULL,                         
                    submission_format VARCHAR(20) NOT NULL,      
                    filter_tag VARCHAR(50) NOT NULL,             
                    deadline TIMESTAMP NOT NULL,                 
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)
            
            # 3. Submissions Table to track student file/text uploads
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
            
            # 4. Admin ID Table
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
            print("✅ All database tables successfully initialized and verified.")
        except Exception as e:
            print(f"❌ Table Initialization Error: {e}")

def auto_set_webhook():
    if BOT_TOKEN and RAW_VERCEL_URL and "Not configured" not in WEBHOOK_URL:
        try:
            api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/setWebhook"
            response = requests.get(api_url, params={"url": WEBHOOK_URL}, timeout=5)
            result = response.json()
            if result.get("ok"):
                print("✅ Webhook automatically registered with Telegram successfully!")
            else:
                print(f"⚠️ Auto-webhook registration warning: {result.get('description')}")
        except Exception as e:
            print(f"❌ Could not auto-register webhook: {e}")

init_db()
auto_set_webhook()

def check_system_health():
    health = {
        "db_status": "Disconnected 🔴",
        "db_error": None,
        "bot_status": "Disconnected 🔴",
        "bot_name": None,
        "bot_username": None
    }

    try:
        conn = get_db_connection()
        if conn:
            cur = conn.cursor()
            cur.execute("SELECT 1;")
            cur.fetchone()
            cur.close()
            conn.close()
            health["db_status"] = "Connected 🟢 (Operational)"
        else:
            health["db_error"] = "DATABASE_URL environment variable missing or invalid."
    except Exception as e:
        health["db_status"] = "Error 🔴"
        health["db_error"] = str(e)

    if BOT_TOKEN:
        try:
            response = requests.get(f"https://api.telegram.org/bot{BOT_TOKEN}/getMe", timeout=5)
            data = response.json()
            if data.get("ok"):
                bot_info = data.get("result", {})
                health["bot_status"] = "Connected 🟢 (Active)"
                health["bot_name"] = bot_info.get("first_name")
                health["bot_username"] = bot_info.get("username")
            else:
                health["bot_status"] = "Invalid Token 🔴"
                health["bot_error_telegram"] = data.get("description", "Unknown error")
        except Exception as e:
            health["bot_status"] = "Network Error 🟡"
            health["bot_error_telegram"] = str(e)
    else:
        health["bot_status"] = "Missing Token ⚠️"

    return health

# Dashboard template now includes a Send Message Form block
DASHBOARD_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Telegram Bot Diagnostics & Dashboard</title>
    <style>
        body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #f4f7f6; margin: 0; padding: 20px; color: #333; }
        .container { max-width: 1000px; margin: auto; background: white; padding: 25px; border-radius: 8px; box-shadow: 0 4px 6px rgba(0,0,0,0.1); }
        h1 { color: #0088cc; font-size: 24px; margin-top: 0; }
        .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 15px; margin-bottom: 20px; }
        .card { background: #f8f9fa; border: 1px solid #e9ecef; border-radius: 6px; padding: 15px; }
        .card h3 { margin-top: 0; font-size: 15px; color: #495057; border-bottom: 1px solid #dee2e6; padding-bottom: 8px; }
        .card p { font-size: 13px; margin: 6px 0; }
        .config-full { background: #e8f4fd; padding: 12px; border-radius: 6px; font-size: 13px; margin-bottom: 20px; border-left: 4px solid #0088cc; }
        .send-box { background: #fff8e1; border: 1px solid #ffe082; border-radius: 6px; padding: 15px; margin-bottom: 20px; border-left: 4px solid #ffb300; }
        .send-box input, .send-box textarea { width: 100%; padding: 8px; margin: 5px 0 12px 0; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box; font-family: inherit; }
        .send-box button { background: #0088cc; color: white; border: none; padding: 10px 15px; border-radius: 4px; cursor: pointer; font-weight: bold; }
        .send-box button:hover { background: #006699; }
        .status-bar { font-size: 13px; color: #6c757d; margin-bottom: 15px; float: right; }
        table { width: 100%; border-collapse: collapse; margin-top: 10px; }
        th, td { padding: 12px; text-align: left; border-bottom: 1px solid #ddd; font-size: 14px; }
        th { background-color: #f8f9fa; }
        tr:hover { background-color: #f1f1f1; }
        .no-msg { text-align: center; color: #888; padding: 20px; }
        .error-text { color: #dc3545; font-size: 11px; word-break: break-all; }
    </style>
    <meta http-equiv="refresh" content="15">
</head>
<body>
    <div class="container">
        <div class="status-bar">🔄 Auto-refreshing every 15s</div>
        <h1>🤖 Bot Diagnostics & Dashboard</h1>
        
        <!-- SYSTEM HEALTH STATUS CARDS -->
        <div class="grid">
            <div class="card">
                <h3>🗄️ Aiven Database Status</h3>
                <p><b>State:</b> {{ health.db_status }}</p>
                {% if health.db_error %}
                    <p class="error-text"><b>Error:</b> {{ health.db_error }}</p>
                {% endif %}
            </div>

            <div class="card">
                <h3>🤖 Telegram API Connection</h3>
                <p><b>State:</b> {{ health.bot_status }}</p>
                {% if health.bot_username %}
                    <p><b>Bot Name:</b> {{ health.bot_name }} (@{{ health.bot_username }})</p>
                {% endif %}
                {% if health.bot_error_telegram %}
                    <p class="error-text"><b>Error:</b> {{ health.bot_error_telegram }}</p>
                {% endif %}
            </div>
        </div>

        <!-- OUTBOUND MESSAGE SENDER BLOCK -->
        <div class="send-box">
            <h3>📤 Send Message to User from Dashboard</h3>
            <form action="/send" method="POST">
                <label for="chat_id"><b>Recipient Chat ID / User ID:</b> (Copy from the table below)</label>
                <input type="text" id="chat_id" name="chat_id" placeholder="e.g., 7760238762" required>
                
                <label for="message"><b>Message Text:</b></label>
                <textarea id="message" name="message" rows="3" placeholder="Type your response to the user here..." required></textarea>
                
                <button type="submit">Send Message via Bot 🚀</button>
            </form>
        </div>

        <div class="config-full">
            <b>Webhook Target Configured:</b> <code>{{ webhook_url }}</code><br>
            <b>Admin ID Reference:</b> <code>{{ admin_id }}</code>
        </div>
        
        <h3>📥 Stored Historical Messages</h3>
        <table>
            <thead>
                <tr>
                    <th>Time</th>
                    <th>User ID</th>
                    <th>Name</th>
                    <th>Username</th>
                    <th>Message</th>
                </tr>
            </thead>
            <tbody>
                {% if messages %}
                    {% for msg in messages %}
                    <tr>
                        <td>{{ msg[1] }}</td>
                        <td><code>{{ msg[2] }}</code></td>
                        <td>{{ msg[3] }}</td>
                        <td>@{{ msg[4] }}</td>
                        <td><b>{{ msg[5] }}</b></td>
                    </tr>
                    {% endfor %}
                {% else %}
                    <tr><td colspan="5" class="no-msg">No messages logged in DB yet. Send a message to your bot!</td></tr>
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
    messages = []
    conn = get_db_connection()
    if conn:
        try:
            cur = conn.cursor()
            cur.execute("SELECT id, timestamp, user_id, name, username, text FROM telegram_messages ORDER BY id DESC LIMIT 25;")
            messages = cur.fetchall()
            cur.close()
            conn.close()
        except Exception as e:
            print(f"❌ Error fetching messages from DB: {e}")

    return render_template_string(
        DASHBOARD_TEMPLATE, 
        messages=messages,
        webhook_url=WEBHOOK_URL,
        admin_id=ADMIN_ID or "Not Set",
        token_val=BOT_TOKEN or "MISSING_TOKEN",
        health=health_data
    )

@app.route("/send", methods=["POST"])
def send_message():
    """Takes form data from dashboard and pushes an outbound message via Telegram API."""
    chat_id = request.form.get("chat_id")
    text = request.form.get("message")

    if BOT_TOKEN and chat_id and text:
        try:
            telegram_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
            payload = {
                "chat_id": chat_id,
                "text": f"👨‍💻 [Admin Dashboard Reply]:\n{text}"
            }
            response = requests.post(telegram_url, json=payload, timeout=5)
            print(f"📤 Outbound message response: {response.json()}")
        except Exception as e:
            print(f"❌ Error sending outbound message: {e}")

    return redirect(url_for("dashboard"))

@app.route("/webhook", methods=["POST"])
def telegram_webhook():
    data = request.get_json(silent=True)

    if data and "message" in data:
        message = data["message"]
        user = message.get("from", {})
        
        user_id = user.get("id")
        first_name = user.get("first_name", "Unknown")
        username = user.get("username", "no_username")
        text = message.get("text", "[Non-text payload]")
        timestamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        print(f"📩 [WEBHOOK] Processing message from {first_name}: {text}")

        conn = get_db_connection()
        if conn:
            try:
                cur = conn.cursor()
                cur.execute(
                    "INSERT INTO telegram_messages (timestamp, user_id, name, username, text) VALUES (%s, %s, %s, %s, %s);",
                    (timestamp, user_id, first_name, username, text)
                )
                conn.commit()
                cur.close()
                conn.close()
            except Exception as e:
                print(f"❌ Database Insert Error: {e}")

    return jsonify({"status": "ok"}), 200

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
