"""Windowed entry point used by the Windows launcher."""
import sys


if __name__ == "__main__":
    try:
        from .app import main

        main()
    except Exception as exc:
        if sys.platform != "win32" or sys.stderr is not None:
            raise
        from ctypes import windll

        from .i18n import normalize_language, translate
        from PySide6.QtCore import QSettings

        language = normalize_language(QSettings("OpenELAB", "AtomTranslate").value("ui/language", "zh-CN"))
        windll.user32.MessageBoxW(
            None,
            translate(language, "startup_error", error=exc),
            translate(language, "window_title"),
            0x10,
        )
        sys.exit(1)
