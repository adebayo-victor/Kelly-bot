from flask import Flask
from models.database import init_db
from routes.webhook import webhook_bp
from routes.health import health_bp

app = Flask(__name__)

# Initialize database
init_db()

# Register blueprints
app.register_blueprint(webhook_bp)
app.register_blueprint(health_bp)

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)
