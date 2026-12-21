"""Windowless Windows launcher for Keyboard Studio."""
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from keyboardrgb_gui import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
