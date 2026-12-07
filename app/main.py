"""ASGI entry point: `uvicorn app.main:app`. Settings are read once here."""
import os

from app.config import Settings
from app.container import build_container
from app.factory import create_app

_settings = Settings.from_env(os.environ)
app = create_app(_settings, build_container(_settings))
