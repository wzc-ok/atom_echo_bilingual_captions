import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from desktop.app import Window


class PortSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_refresh_lists_bluetooth_first_and_keeps_usb_ports_available(self):
        ports = [
            SimpleNamespace(device="COM42", hwid="USB VID:PID=0403:6001", description="USB Serial Port"),
            SimpleNamespace(device="COM43", hwid="BTHENUM\\atom", description="Bluetooth output"),
            SimpleNamespace(device="COM15", hwid="BTHENUM\\other", description="Bluetooth input"),
        ]
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder) / "settings.ini"), QSettings.IniFormat)
            settings.setValue("port", "COM43")
            with patch("desktop.app.QSettings", return_value=settings), patch(
                "desktop.app.comports", return_value=ports
            ):
                window = Window()
                try:
                    self.assertEqual(
                        [window.ports.itemText(i) for i in range(window.ports.count())],
                        ["COM15", "COM43", "COM42"],
                    )
                    self.assertEqual(window.ports.currentText(), "COM43")
                    self.assertEqual(window.ports.itemData(0, Qt.ToolTipRole), "Bluetooth input")
                    self.assertEqual(window.ports.itemData(2, Qt.ToolTipRole), "USB Serial Port")
                finally:
                    window.close()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
