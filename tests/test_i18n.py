import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from desktop.app import Window
from desktop.i18n import BACKEND_LABELS, LANGUAGES, TEXT, backend_label, message, render


class I18nTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_translation_tables_have_the_same_keys(self):
        self.assertEqual(set(TEXT[LANGUAGES[0]]), set(TEXT[LANGUAGES[1]]))
        self.assertEqual(set(BACKEND_LABELS[LANGUAGES[0]]), set(BACKEND_LABELS[LANGUAGES[1]]))
        self.assertEqual(render("en-US", message("model_ready")), "Model ready, waiting for audio")
        self.assertEqual(backend_label("en-US", "local"), "Local offline")

    def test_window_switches_language_and_subtitle_font(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder) / "settings.ini"), QSettings.IniFormat)
            with patch("desktop.app.QSettings", return_value=settings), patch(
                "desktop.app.comports", return_value=[]
            ):
                window = Window()
                try:
                    self.assertEqual(window.language, "zh-CN")
                    self.assertEqual(window.modes["local"].text(), "本地")
                    window.status_update(message("model_ready"))
                    window.language_picker.setCurrentIndex(window.language_picker.findData("en-US"))
                    self.assertEqual(window.language, "en-US")
                    self.assertEqual(window.modes["local"].text(), "Local")
                    self.assertEqual(window.run_button.text(), "Connect")
                    self.assertIn("Model ready", window.status.text())
                    window.set_font_family("Arial")
                    self.assertEqual(window.subtitle.font().family(), "Arial")
                    self.assertEqual(settings.value("subtitle/fontFamily"), "Arial")
                finally:
                    window.close()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
