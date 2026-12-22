import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from desktop import profanity
from desktop.app import Window


class ProfanityFilterTest(unittest.TestCase):
    def test_words_phrases_and_mixed_language(self):
        raw = ("中文夹着SHIT。", "Damn! What a mother-fucker. This shell class passes.")
        self.assertEqual(profanity.caption_text(*raw, True),
                         ("中文夹着***。", "***! What a ***. This shell class passes."))
        self.assertEqual(profanity.caption_text(*raw, False), raw)

    def test_catalog_spellings_are_preserved(self):
        catalog = profanity.WORD_LIST.with_name("m5-products.json")
        for name in json.loads(catalog.read_text("utf-8"))["names"]:
            with self.subTest(name=name):
                self.assertEqual(profanity.caption_text("", name, True)[1], name)

    def test_live_switch_history_exports_and_saved_preference(self):
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as root:
            def settings(*args):
                return QSettings(str(Path(root) / "test.ini"), QSettings.IniFormat)

            with patch("desktop.app.QSettings", settings), patch("desktop.app.comports", return_value=[]):
                window = Window()
                self.addCleanup(window.close)
                self.assertTrue(window.filter_profanity.isChecked())
                window.single_caption.setChecked(False)
                window.bilingual.setChecked(True)
                window.show_caption(0.0, 1.0, "说了SHIT", "Shit, two ATOM ECHO.", True)
                window.show_caption(1.0, 2.0, "现在damn", "Damn! Use Core2.", False)
                self.assertEqual(window.subtitle.text(), "***, two ATOM ECHO.\n说了***\n\n***! Use Core2.\n现在***")
                self.assertEqual(window.current.text(), "现在***\n***! Use Core2.")
                self.assertIn("***, two ATOM ECHO.", window.history.toPlainText())
                for enabled in (False, True):
                    window.filter_profanity.setChecked(enabled)
                    self.assertEqual("***" in window.subtitle.text(), enabled)
                    self.assertEqual("现在damn" in window.current.text(), not enabled)
                    self.assertEqual("Shit," in window.history.toPlainText(), not enabled)
                    for ext in ("srt", "txt"):
                        output = Path(root) / ("captions." + ext)
                        with patch("desktop.app.QFileDialog.getSaveFileName", return_value=(str(output), "")):
                            window.export()
                        contents = output.read_text("utf-8-sig")
                        self.assertIn("***, two" if enabled else "Shit, two", contents)
                        self.assertNotIn("Core2", contents)  # current draft is never exported
                        if ext == "txt":
                            self.assertIn("说了***" if enabled else "说了SHIT", contents)
                window.filter_profanity.setChecked(False)
                reopened = Window()
                self.addCleanup(reopened.close)
                self.assertFalse(reopened.filter_profanity.isChecked())

    def test_english_overlay_repeats_only_the_projected_words_in_bilingual_mode(self):
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as root:
            settings = QSettings(str(Path(root) / "test.ini"), QSettings.IniFormat)
            with patch("desktop.app.QSettings", return_value=settings), patch("desktop.app.comports", return_value=[]):
                window = Window()
                try:
                    window.single_caption.setChecked(False)
                    window.show_caption(0, 1, "connect the two devices to the", "Connect the two devices to the", False)
                    self.assertEqual(window.subtitle.text(), "Connect the two devices to the")
                    window.bilingual.setChecked(True)
                    self.assertEqual(window.subtitle.text(), "Connect the two devices to the\nConnect the two devices to the")
                    window.show_caption(0, 2, "damn the device", "Damn the device", True)
                    self.assertEqual(window.subtitle.text(), "*** the device\n*** the device")
                    window.filter_profanity.setChecked(False)
                    self.assertEqual(window.subtitle.text(), "Damn the device\nDamn the device")
                    window.bilingual.setChecked(False)
                    self.assertEqual(window.subtitle.text(), "Damn the device")
                    window.show_caption(2, 3, "连接设备", "Connect the device", True)
                    window.bilingual.setChecked(True)
                    self.assertEqual(window.subtitle.text(), "Damn the device\nDamn the device\n\nConnect the device\n连接设备")
                    window.filter_profanity.setChecked(True)
                    self.assertIn("*** the device\n*** the device", window.subtitle.text())
                finally:
                    window.close()
