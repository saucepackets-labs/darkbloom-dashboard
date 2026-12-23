#!/bin/bash
# collect.sh — started every 5 minutes by the LaunchAgent <prefix>.darkbloom-dash.
# The collector itself is collect.py (Python since 2026-11-12).

exec /usr/bin/python3 "$(cd "$(dirname "$0")" && pwd)/collect.py" "$@"
