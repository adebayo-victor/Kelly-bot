import os
from dotenv import load_dotenv

load_dotenv()

# Telegram
TELEGRAM_BOT_TOKEN = os.getenv('TELEGRAM_BOT_TOKEN')
TELEGRAM_WEBHOOK_URL = os.getenv('TELEGRAM_WEBHOOK_URL')
TELEGRAM_WEBHOOK_SECRET = os.getenv('TELEGRAM_WEBHOOK_SECRET')

# Database
DATABASE_URL = os.getenv('DATABASE_URL', 'postgresql://localhost:5432/kelly_bot')

# Cloudinary
CLOUDINARY_CLOUD_NAME = os.getenv('CLOUDINARY_CLOUD_NAME')
CLOUDINARY_API_KEY = os.getenv('CLOUDINARY_API_KEY')
CLOUDINARY_API_SECRET = os.getenv('CLOUDINARY_API_SECRET')

# Marketplace API
MARKETPLACE_API_URL = os.getenv('MARKETPLACE_API_URL', 'http://localhost:8000/api')
MARKETPLACE_API_KEY = os.getenv('MARKETPLACE_API_KEY')
