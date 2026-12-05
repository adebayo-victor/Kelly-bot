import cloudinary
import cloudinary.uploader
from config import CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY, CLOUDINARY_API_SECRET

# Configure Cloudinary
cloudinary.config(
    cloud_name=CLOUDINARY_CLOUD_NAME,
    api_key=CLOUDINARY_API_KEY,
    api_secret=CLOUDINARY_API_SECRET
)

def upload_file(file_bytes, filename):
    """Upload file to Cloudinary and return URL"""
    result = cloudinary.uploader.upload(
        file_bytes,
        folder='kelly_submissions',
        resource_type='auto',
        public_id=None  # auto-generate ID
    )
    return result['secure_url']
