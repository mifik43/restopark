"""Public deployment entry point; local VS Code can still use app:app."""
import os
if os.getenv('RESTOPARK_PRODUCTION','').lower() not in ('1','true','yes'):
    raise RuntimeError('Set RESTOPARK_PRODUCTION=true and configure HTTPS/PostgreSQL before serving publicly.')
from app import app  # noqa:F401,E402
