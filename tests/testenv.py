"""Imported first by the tests: they run on fixtures/settings.json, never on this Mac's own settings."""
import os
import sys

SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "settings.json")
os.environ["DASH_SETTINGS"] = SETTINGS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CODE = os.path.join(ROOT, "backend")
sys.path[:0] = [CODE, ROOT]          # the app's modules, and doctor.py
