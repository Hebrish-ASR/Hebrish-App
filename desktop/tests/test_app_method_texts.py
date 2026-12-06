"""Every install method has a Settings > App updates text (1.055).

The Microsoft Store build (method "msix") crashed at start with KeyError: 'msix' because the
text table in window.settings_page had no entry for it (bug report, 2026-12-05).
"""
from pathlib import Path

from hebrish import app_update

WINDOW = Path(__file__).resolve().parents[1] / "hebrish" / "ui" / "window.py"


def test_every_install_method_has_a_settings_text():
    src = WINDOW.read_text(encoding="utf-8")
    block = src[src.index('card("App updates")'):]
    block = block[:block.index("app_method")]
    missing = [m for m in app_update.METHODS if f'"{m}":' not in block]
    assert not missing, f"no App updates text for {missing}"
