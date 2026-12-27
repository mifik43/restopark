import secrets
import os

class Config:
    SECRET_KEY = os.getenv('SECRET_KEY') or secrets.token_hex(32)
    SQLALCHEMY_DATABASE_URI = os.getenv('DATABASE_URL') or 'sqlite:///restopark.db'
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    UPLOAD_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'uploads')
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024
    ADMIN_USERNAME = os.getenv('ADMIN_USERNAME')
    ADMIN_PASSWORD = os.getenv('ADMIN_PASSWORD')

    PRINTER_TYPE = os.getenv('PRINTER_TYPE','file')
    PRINTER_USB_VENDOR = int(os.getenv('PRINTER_USB_VENDOR','0'),0)
    PRINTER_USB_PRODUCT = int(os.getenv('PRINTER_USB_PRODUCT','0'),0)
    PRINTER_NETWORK_HOST = os.getenv('PRINTER_NETWORK_HOST','')
    PRINTER_NETWORK_PORT = int(os.getenv('PRINTER_NETWORK_PORT','9100'))
    PRINTER_FILE_PATH = os.getenv('PRINTER_FILE_PATH','receipt-test.bin')