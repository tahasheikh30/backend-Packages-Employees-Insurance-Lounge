"""ASGI entry point: `uvicorn app.main:app`. Settings are read once here."""
import os

from app.config import Settings
from app.factory import create_app

app = create_app(Settings.from_env(os.environ))
