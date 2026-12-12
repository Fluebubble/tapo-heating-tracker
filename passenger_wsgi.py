"""Entry point for Passenger (cPanel "Setup Python App")."""

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from server.app import app as application  # noqa: E402,F401
