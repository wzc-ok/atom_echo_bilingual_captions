import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import sentencepiece as spm
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from desktop.app import Window
from desktop.bilingual import bilingual_target
from desktop.caption_text import ProductCatalog
from desktop.cloud_protocols import Doubao, Qwen, SubtitlePairs
from desktop.credentials import CloudCredentials
from desktop.models import Translator
from desktop.translation import direction_label


class TranslationDirectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_reverse_direction_translates_english_and_preserves_chinese(self):
        catalog = ProductCatalog()
        translated = bilingual_target(
            "please turn on the microphone，请确认",
            catalog,
            lambda text: "请打开麦克风" if "microphone" in text else text,
            direction="en-zh",
        )
        self.assertIn("请打开麦克风", translated)
        self.assertIn("请确认", translated)

    def test_local_translator_uses_reverse_model_folder(self):
        model = io.BytesIO()
        spm.SentencePieceTrainer.train(
            sentence_iterator=iter(["please turn on the device"]),
            model_writer=model,
            model_type="char",
            vocab_size=20,
            hard_vocab_limit=False,
            minloglevel=2,
        )
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "models"
            translation = folder / "translation-en-zh"
            translation.mkdir(parents=True)
            for name in ("source.spm", "target.spm"):
                (translation / name).write_bytes(model.getvalue())
            with patch("desktop.models.MODELS", folder), patch("desktop.models.ctranslate2.Translator") as engine:
                translator = Translator("en-zh")
            self.assertEqual(translator.direction, "en-zh")
            self.assertEqual(engine.call_args.args[0], str(translation))

    def test_cloud_protocols_receive_chinese_target_language(self):
        pairs = SubtitlePairs(Mock(), direction="en-zh")
        credentials = CloudCredentials("key", "workspace")
        doubao = Doubao(pairs, {}, credentials, direction="en-zh")
        qwen = Qwen(pairs, {}, credentials, direction="en-zh")
        self.assertEqual(doubao.direction, "en-zh")
        self.assertEqual(qwen.direction, "en-zh")
        self.assertEqual(direction_label("en-US", "en-zh"), "English → Chinese")

    def test_window_persists_translation_direction(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder) / "settings.ini"), QSettings.IniFormat)
            with patch("desktop.app.QSettings", return_value=settings), patch(
                "desktop.app.comports", return_value=[]
            ):
                window = Window()
                try:
                    window.direction_picker.setCurrentIndex(window.direction_picker.findData("en-zh"))
                    self.assertEqual(window.direction, "en-zh")
                    self.assertEqual(settings.value("translation/direction"), "en-zh")
                finally:
                    window.close()
            self.app.processEvents()

    def test_reverse_direction_bilingual_overlay_keeps_english_source(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder) / "settings.ini"), QSettings.IniFormat)
            with patch("desktop.app.QSettings", return_value=settings), patch(
                "desktop.app.comports", return_value=[]
            ):
                window = Window("en-zh")
                try:
                    window.bilingual.setChecked(True)
                    window.show_caption(0, 1, "Please turn on the device.", "请打开设备。", True)
                    self.assertEqual(window.subtitle.text(), "请打开设备。\nPlease turn on the device.")
                finally:
                    window.close()
            self.app.processEvents()

    def test_reverse_direction_keeps_two_chinese_lines_for_chinese_source(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder) / "settings.ini"), QSettings.IniFormat)
            with patch("desktop.app.QSettings", return_value=settings), patch(
                "desktop.app.comports", return_value=[]
            ):
                window = Window("en-zh")
                try:
                    window.bilingual.setChecked(True)
                    window.show_caption(0, 1, "你好。", "你好。", True)
                    self.assertEqual(window.subtitle.text(), "你好。\n你好。")
                finally:
                    window.close()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
