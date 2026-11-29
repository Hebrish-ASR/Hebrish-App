"""AppImage entry point (AppRun runs `python3 -I run.py`): isolated mode ignores PYTHON* variables,
so nothing from the user's environment leaks in, and nothing of ours leaks into the apps it starts."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hebrish_installer.__main__ import main  # noqa: E402

sys.exit(main())
