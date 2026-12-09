import os
import datetime
from flask import Flask, render_template_string, request, jsonify
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

app = Flask(__name__)

# Fetch configuration from environment variables
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
ADMIN_ID = os.getenv("TELEGRAM_ADMIN_ID")
RAW_VERCEL_URL = os.getenv("VERCEL_URL", "")

# Automatically construct the full webhook URL block
# If VERCEL_URL is set, it builds "https://your-app.vercel.app/webhook"
# Falls back gracefully for local testing if needed
if RAW_VERCEL_URL:
    BASE_URL = RAW_VERCEL_URL if RAW_VERCEL_URL.startswith("http") else f"https://{RAW_VERCEL_URL}"
    WEBHOOK_URL = f"{BASE_URL.rstrip('/')}/webhook"
else:
    WEBHOOK_URL = "Not configured (Missing VERCEL_URL in env)"

# In-memory message store (Note: On serverless platforms like Vercel, 
# memory resets on cold starts, but it works great for live testing sessions)
recent_messages = []
MAX_STORED_MESSAGES = 20

DASHBOARD_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Telegram Bot Dashboard</title>
    <style>
        body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #f4f7f6; margin: 0; padding: 20px; color: #333; }
        .container { max-width: 900px; margin: auto; background: white; padding: 25px; border-radius: 8px; box-shadow: 0 4px 6px rgba(0,0,0,0.1); }
        h1 { color: #0088cc; font-size: 24px; margin-top: 0; }
        .config-box { background: #e8f4fd; padding: 12px; border-radius: 6px; font-size: 13px; margin-bottom: 20px; border-left: 4px solid #0088cc; }
        .status { font-size: 14px; color: #28a745; margin-bottom: 15px; font-weight: bold; }
        table { width: 100%; border-collapse: collapse; margin-top: 10px; }
        th, td { padding: 12px; text-align: left; border-bottom: 1px solid #ddd; font-size: 14px; }
        th { background-color: #f8f9fa; }
        tr:hover { background-color: #f1f1f1; }
        .no-msg { text-align: center; color: #888; padding: 20px; }
    </style>
    <meta http-equiv="refresh" content="5">
</head>
<body>
    <div class="container">
        <h1>🤖 Telegram Bot Dashboard (Vercel Ready)</h1>
        <div class="status">● Server Online & Listening</div>
        
        <div class="config-box">
            <b>Config Status:</b><br>
            • Admin ID Loaded: <code>{{ admin_id }}</code><br>
            • Target Webhook Endpoint: <code>{{ webhook_url }}</code>
        </div>
        
        <h3>Live Incoming Messages</h3>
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
                        <td>{{ msg.time }}</td>
                        <td><code>{{ msg.user_id }}</code></td>
                        <td>{{ msg.name }}</td>
                        <td>@{{ msg.username }}</td>
                        <td><b>{{ msg.text }}</b></td>
                    </tr>
                    {% endfor %}
                {% else %}
                    <tr><td colspan="5" class="no-msg">No messages captured yet. Send a message to your bot!</td></tr>
                {% endif %}
            </tbody>
        </table>
    </div>
</body>
</html>
"""

@app.route("/", methods=["GET"])
def dashboard():
    return render_template_string(
        DASHBOARD_TEMPLATE, 
        messages=list(reversed(recent_messages)),
        admin_id=ADMIN_ID or "Not Set",
        webhook_url=WEBHOOK_URL
    )

@app.route("/webhook", methods=["POST"])
def telegram_webhook():
    data = request.get_json(silent=True)

    if data and "message" in data:
        message = data["message"]
        chat = message.get("chat", {})
        user = message.get("from", {})
        
        user_id = user.get("id")
        first_name = user.get("first_name", "Unknown")
        username = user.get("username", "no_username")
        text = message.get("text", "[Non-text payload]")
        timestamp = datetime.datetime.fromtimestamp(message.get("date", 0)).strftime('%H:%M:%S')

        # Optional security check using your env ADMIN_ID block
        is_admin = str(user_id) == str(ADMIN_ID)
        
        print("\n" + "="*40)
        print(f"📩 MESSAGE | UserID: {user_id} | Admin? {is_admin}")
        print(f"From: {first_name} (@{username})")
        print(f"Text: {text}")
        print("="*40 + "\n")

        recent_messages.append({
            "time": timestamp,
            "user_id": user_id,
            "name": first_name,
            "username": username,
            "text": text
        })

        if len(recent_messages) > MAX_STORED_MESSAGES:
            recent_messages.pop(0)

    return jsonify({"status": "success"}), 200

# Required for local execution testing
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
