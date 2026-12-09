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
        .btn-promote { background: #28a745; color: white; border: none; padding: 6px 12px; border-radius: 4px; cursor: pointer; font-weight: bold; font-size: 12px; text-decoration: none; display: inline-block;}
        .btn-promote:hover { background: #218838; }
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

        <h3>👑 Known Users Who Messaged the Bot (Click to Promote)</h3>
        <table>
            <thead>
                <tr>
                    <th>User ID</th>
                    <th>Name</th>
                    <th>Username</th>
                    <th>Action</th>
                </tr>
            </thead>
            <tbody>
                {% if known_users %}
                    {% for u in known_users %}
                    <tr>
                        <td><code>{{ u[0] }}</code></td>
                        <td><b>{{ u[1] }}</b></td>
                        <td>@{{ u[2] }}</td>
                        <td>
                            <form action="/promote" method="POST" style="margin:0;">
                                <input type="hidden" name="telegram_user_id" value="{{ u[0] }}">
                                <input type="hidden" name="name" value="{{ u[1] }}">
                                <button type="submit" class="btn-promote">Promote to Admin 🛡️</button>
                            </form>
                        </td>
                    </tr>
                    {% endfor %}
                {% else %}
                    <tr><td colspan="4" class="no-msg">No users recorded yet. Send a message to your bot!</td></tr>
                {% endif %}
            </tbody>
        </table>

        <h3 style="margin-top:30px;">Current Database Admins</h3>
        <ul>
            {% if admins %}
                {% for adm in admins %}
                    <li><b>{{ adm[2] }}</b> (ID: <code>{{ adm[1] }}</code>) added on {{ adm[3] }}</li>
                {% endfor %}
            {% else %}
                <li>No extra database admins found (Env fallback active).</li>
            {% endif %}
        </ul>

        <h3 style="margin-top:30px;">📚 Active Assignments</h3>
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

        <h3 style="margin-top:30px;">📥 Student Submissions Log</h3>
        <table>
            <thead>
                <tr>
                    <th>Code</th>
                    <th>Student ID</th>
                    <th>Name</th>
                    <th>File Info</th>
                    <th>Time</th>
                </tr>
            </thead>
            <tbody>
                {% if submissions %}
                    {% for sub in submissions %}
                    <tr>
                        <td><code>{{ sub[1] }}</code></td>
                        <td>{{ sub[2] }}</td>
                        <td>{{ sub[3] }}</td>
                        <td>{{ sub[4] }}</td>
                        <td>{{ sub[5] }}</td>
                    </tr>
                    {% endfor %}
                {% else %}
                    <tr><td colspan="5" class="no-msg">No student submissions received yet.</td></tr>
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
    submissions = []
    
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
            
            # Get unique users safely via sub-select query
            cur.execute("""
                SELECT DISTINCT user_id, 
                       (SELECT name FROM telegram_messages WHERE user_id = tm.user_id ORDER BY id DESC LIMIT 1) as name,
                       (SELECT username FROM telegram_messages WHERE user_id = tm.user_id ORDER BY id DESC LIMIT 1) as username
                FROM telegram_messages tm
                ORDER BY user_id DESC;
            """)
            known_users = cur.fetchall()

            # Get student submissions log
            cur.execute("SELECT id, assignment_code, student_id, student_name, file_info, submitted_at FROM submissions ORDER BY id DESC LIMIT 20;")
            submissions = cur.fetchall()
            
            cur.close()
            conn.close()
        except Exception as e:
            print(f"❌ DB fetch error: {e}")

    return render_template_string(
        DASHBOARD_TEMPLATE, 
        assignments=assignments,
        admins=admins,
        known_users=known_users,
        submissions=submissions,
        health=health_data
    )

@app.route("/promote", methods=["POST"])
def promote_admin():
    tg_id = request.form.get("telegram_user_id")
    name = request.form.get("name", "Admin")
    timestamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    if tg_id:
        conn = get_db_connection()
        if conn:
            try:
                cur = conn.cursor()
                cur.execute(
                    "INSERT INTO admin_id (telegram_user_id, name, added_at) VALUES (%s, %s, %s) ON CONFLICT (telegram_user_id) DO NOTHING;",
                    (tg_id, name, timestamp)
                )
                conn.commit()
                cur.close()
                conn.close()
                
                send_telegram_message(tg_id, f"🎉 Hello {name}, you have been promoted to an Administrator!")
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

        # 1. Log incoming message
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

        # 2. Assignment Creation (Admin Format: assignment create/title/content/format/filter/deadline)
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

        # 3. Assignment Discovery (Format: assignment/<filter>)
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

        # 4. Student Assignment Submission (Format: /submit CODE)
        elif text.startswith("/submit") or "document" in message:
            doc = message.get("document")
            parts = text.split()
            
            if len(parts) >= 2:
                code = parts[1].strip().upper()
                conn = get_db_connection()
                if conn:
                    cur = conn.cursor()
                    cur.execute("SELECT assignment_code, submission_format, deadline FROM assignments WHERE assignment_code = %s;", (code,))
                    assignment = cur.fetchone()
                    cur.close()
                    conn.close()

                    if assignment:
                        db_code, req_format, deadline = assignment
                        
                        # Compare deadline safely
                        now = datetime.datetime.now()
                        if now > deadline:
                            send_telegram_message(chat_id, f"❌ Submission failed: The deadline for assignment `{code}` has passed.")
                        else:
                            file_desc = "Text Submission"
                            if doc:
                                file_name = doc.get("file_name", "unknown_file")
                                file_desc = f"File: {file_name}"

                            # Save submission to database
                            conn = get_db_connection()
                            if conn:
                                cur = conn.cursor()
                                cur.execute(
                                    "INSERT INTO submissions (assignment_code, student_id, student_name, file_info) VALUES (%s, %s, %s, %s);",
                                    (code, user_id, first_name, file_desc)
                                )
                                conn.commit()
                                cur.close()
                                conn.close()
                                send_telegram_message(chat_id, f"✅ Success! Your submission for assignment `{code}` has been recorded.")
                    else:
                        send_telegram_message(chat_id, f"❌ Assignment code `{code}` not found.")
            else:
                send_telegram_message(chat_id, "⚠️ Please specify the assignment code.\nExample: `/submit BIO-1234`")

        elif text == "/start":
            send_telegram_message(chat_id, "Welcome to the Assignment Bot! 🎓\n- To search assignments, type: `assignment/YourFilter`\n- To submit, type: `/submit CODE` with your file")

    return jsonify({"status": "ok"}), 200

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
