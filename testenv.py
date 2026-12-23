"""Imported first by the tests: they run on fixtures/settings.json, never on this Mac's own settings."""
import os

SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "settings.json")
os.environ["DASH_SETTINGS"] = SETTINGS
