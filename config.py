import os
import secrets


def env_flag(name, default=False):
    return os.environ.get(name, str(default)).lower() in {'1', 'true', 'yes'}


class Config:
    # A missing secret is safe for an isolated development process only. Set a
    # stable, randomly generated secret in every production worker.
    EXPLICIT_SECRET_KEY = bool(os.getenv('SECRET_KEY'))
    SECRET_KEY = os.getenv('SECRET_KEY') or secrets.token_hex(32)
    PRODUCTION_MODE = env_flag('RESTOPARK_PRODUCTION', False)
    TRUST_REVERSE_PROXY = env_flag('TRUST_REVERSE_PROXY', False)
    ENABLE_CAMERA_VIEW = env_flag('ENABLE_CAMERA_VIEW', False)
    SQLALCHEMY_DATABASE_URI = os.getenv('DATABASE_URL') or 'sqlite:///restopark.db'
    if SQLALCHEMY_DATABASE_URI.startswith('postgres://'):
        SQLALCHEMY_DATABASE_URI = SQLALCHEMY_DATABASE_URI.replace('postgres://', 'postgresql://', 1)
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    UPLOAD_FOLDER = os.getenv('UPLOAD_FOLDER') or os.path.join(os.path.dirname(__file__), 'static', 'uploads')
    MAX_CONTENT_LENGTH = 10 * 1024 * 1024
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_SECURE = env_flag('SESSION_COOKIE_SECURE', True)
    SESSION_REFRESH_EACH_REQUEST = False
    WTF_CSRF_TIME_LIMIT = 12 * 60 * 60
    # Production guest ordering is scoped to an active table visit.
    ALLOW_UNASSIGNED_GUEST_ORDERS = env_flag('ALLOW_UNASSIGNED_GUEST_ORDERS', False)
    PUBLIC_BASE_URL = os.getenv('PUBLIC_BASE_URL', '')
    RESTAURANT_TIMEZONE = os.getenv('RESTAURANT_TIMEZONE', 'Europe/Moscow')
    # Optional one-time bootstrap, never a compiled-in username/password.
    ADMIN_USERNAME = os.getenv('ADMIN_USERNAME')
    ADMIN_PASSWORD = os.getenv('ADMIN_PASSWORD')
    # Optional developer feedback. One destination and sender are set only
    # in the protected server environment, never by a website visitor.
    DEVELOPER_FEEDBACK_TO = os.getenv('DEVELOPER_FEEDBACK_TO', '')
    DEVELOPER_FEEDBACK_FROM = os.getenv('DEVELOPER_FEEDBACK_FROM', '')
    DEVELOPER_FEEDBACK_SMTP_HOST = os.getenv('DEVELOPER_FEEDBACK_SMTP_HOST', '')
    DEVELOPER_FEEDBACK_SMTP_PORT = os.getenv('DEVELOPER_FEEDBACK_SMTP_PORT', '')
    DEVELOPER_FEEDBACK_SMTP_TLS = os.getenv('DEVELOPER_FEEDBACK_SMTP_TLS', 'starttls').lower()
    DEVELOPER_FEEDBACK_SMTP_USERNAME = os.getenv('DEVELOPER_FEEDBACK_SMTP_USERNAME', '')
    DEVELOPER_FEEDBACK_SMTP_PASSWORD = os.getenv('DEVELOPER_FEEDBACK_SMTP_PASSWORD', '')
    PRINTER_TYPE = os.getenv('PRINTER_TYPE', 'file')
    PRINTER_USB_VENDOR = int(os.getenv('PRINTER_USB_VENDOR', '0'), 0)
    PRINTER_USB_PRODUCT = int(os.getenv('PRINTER_USB_PRODUCT', '0'), 0)
    PRINTER_NETWORK_HOST = os.getenv('PRINTER_NETWORK_HOST', '')
    PRINTER_NETWORK_PORT = int(os.getenv('PRINTER_NETWORK_PORT', '9100'))
    PRINTER_FILE_PATH = os.getenv('PRINTER_FILE_PATH', os.path.join(os.path.dirname(__file__), 'instance', 'receipt-test.bin'))
