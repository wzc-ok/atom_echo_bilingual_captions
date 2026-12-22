import re
import sys
from dataclasses import dataclass
from math import ceil
from pathlib import Path
from threading import Thread
from time import monotonic

from PySide6.QtCore import QObject, Qt, Signal, QSettings, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QLabel,
    QPushButton,
    QRadioButton,
    QComboBox,
    QCheckBox,
    QColorDialog,
    QSpinBox,
    QFontComboBox,
    QFileDialog,
    QTextEdit,
    QVBoxLayout,
    QHBoxLayout,
)
from serial.tools.list_ports import comports
from .overlay import SubtitleOverlay
from . import profanity
from .bilingual import HAN
from .cloud_config import BACKENDS, credential_provider, resolve_backend, validate_backend
from .credential_dialog import CredentialDialog
from .i18n import (
    LANGUAGES,
    LANGUAGE_LABELS,
    StatusMessage,
    backend_label,
    message,
    normalize_language,
    render,
    status_key,
    translate,
)
from .session import Session
from .translation import DEFAULT_DIRECTION, DIRECTIONS, direction_label, normalize_direction


class Events(QObject):
    status = Signal(object)
    caption = Signal(float, float, str, str, bool)
    done = Signal(object)


@dataclass
class ProjectedCaption:
    source: str
    english: str
    final: bool
    read_until: float | None = None
    direction: str = DEFAULT_DIRECTION

    def reading_seconds(self, bilingual):
        minimum, per_word = (5.0, 0.45) if self.final else (3.0, 0.4)
        if self.direction == "en-zh":
            target_length = 0.20 * len(HAN.findall(self.english))
            source_length = 0.45 * len(self.source.split()) if bilingual else 0
        else:
            target_length = per_word * len(self.english.split())
            source_length = 0.20 * len(HAN.findall(self.source)) if bilingual else 0
        return max(minimum, target_length, source_length)


def reading_text(text):
    return " ".join(re.sub(r"[.,!?;:，。！？；：]+(?=\s|$)", "", text).casefold().split())


def timestamp(seconds):
    ms = round(seconds * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


class Window(QWidget):
    def __init__(self, direction_override=None):
        super().__init__()
        self.settings = QSettings("OpenELAB", "AtomTranslate")
        self.language = normalize_language(self.settings.value("ui/language", "zh-CN"))
        saved_direction = self.settings.value("translation/direction", DEFAULT_DIRECTION)
        self.direction = normalize_direction(direction_override or saved_direction)
        if direction_override in DIRECTIONS:
            self.settings.setValue("translation/direction", self.direction)
        self.setWindowTitle(translate(self.language, "window_title"))
        self.resize(700, 450)
        self.events = Events()
        self.events.status.connect(self.status_update)
        self.events.caption.connect(self.show_caption)
        self.events.done.connect(self.complete)
        self.session = None
        self.rows = []
        self.current_pair = None
        self.projected = {}
        self.skipped_drafts = set()
        self.read_timer = QTimer(self)
        self.read_timer.setSingleShot(True)
        self.read_timer.setTimerType(Qt.PreciseTimer)
        self.read_timer.timeout.connect(self.refresh_projection)
        self.final_starts = set()
        self.display_start = -1
        self.file = ""
        self.active_backend = "local"
        self.pending_reset = False
        self.provider_credentials = {}
        self.last_status = message("startup_prompt")
        self.status_has_backend = False
        self.mode_picker = QWidget()
        mode_layout = QHBoxLayout(self.mode_picker)
        mode_layout.setContentsMargins(0, 0, 0, 0)
        self.modes = {}
        for key in ("local", "cloud", "hybrid"):
            button = QRadioButton()
            mode_layout.addWidget(button)
            self.modes[key] = button
        self.provider = QComboBox()
        for key in BACKENDS:
            if key not in ("local", "hybrid"):
                self.provider.addItem(backend_label(self.language, key), key)
        self.language_label = QLabel()
        self.language_picker = QComboBox()
        for language in LANGUAGES:
            self.language_picker.addItem(LANGUAGE_LABELS[language], language)
        self.language_picker.setCurrentIndex(self.language_picker.findData(self.language))
        self.language_picker.currentIndexChanged.connect(self.change_language)
        saved_backend = resolve_backend(self.settings.value("cloud/provider", "doubao"))
        self.provider.setCurrentIndex(max(0, self.provider.findData(saved_backend)))
        legacy_mode = "local"
        if self.settings.value("cloud/enabled", False, type=bool):
            legacy_mode = "hybrid" if saved_backend == "hybrid" else "cloud"
        mode = self.settings.value("processing/mode", legacy_mode)
        self.modes.get(mode, self.modes["local"]).setChecked(True)
        self.api_settings = QPushButton()
        self.api_settings.clicked.connect(self.configure_api)
        for button in self.modes.values():
            button.toggled.connect(self.mode_toggled)
        self.provider.currentIndexChanged.connect(self.update_mode_controls)
        self.direction_label = QLabel()
        self.direction_picker = QComboBox()
        for direction in DIRECTIONS:
            self.direction_picker.addItem(direction_label(self.language, direction), direction)
        self.direction_picker.setCurrentIndex(self.direction_picker.findData(self.direction))
        self.direction_picker.currentIndexChanged.connect(self.change_direction)
        self.update_mode_controls()
        self.ports = QComboBox()
        self.ports.setEditable(True)
        self.refresh = QPushButton()
        self.refresh.clicked.connect(self.refresh_ports)
        self.choose = QPushButton()
        self.choose.clicked.connect(self.choose_file)
        self.run_button = QPushButton()
        self.run_button.clicked.connect(self.toggle)
        self.record = QCheckBox()
        self.bilingual = QCheckBox()
        self.bilingual.setChecked(self.settings.value("subtitle/bilingual", False, type=bool))
        self.single_caption = QCheckBox()
        self.single_caption.setChecked(self.settings.value("subtitle/singleCaption", True, type=bool))
        self.filter_profanity = QCheckBox()
        self.filter_profanity.setChecked(self.settings.value(profanity.SETTING, True, type=bool))
        self.filter_profanity.toggled.connect(self.change_profanity_filter)
        self.subtitle = SubtitleOverlay(self.settings, self.language)
        self.subtitle.setWordWrap(not self.single_caption.isChecked())
        self.font_family_label = QLabel()
        self.font_family = QFontComboBox()
        saved_family = self.settings.value("subtitle/fontFamily", "Microsoft YaHei UI", type=str)
        self.font_family.setCurrentFont(QFont(saved_family))
        self.font_family.currentFontChanged.connect(lambda font: self.set_font_family(font.family()))
        self.font_size = QSpinBox()
        self.font_size.setRange(14, 64)
        self.font_size.setValue(30)
        self.font_size.valueChanged.connect(self.set_font)
        self.set_font(30)
        self.font_color_button = QPushButton()
        self.font_color_button.clicked.connect(self.choose_font_color)
        saved_color = QColor(self.settings.value("subtitle/textColor", "#ffffff", type=str))
        self.preview_font_color(saved_color if saved_color.isValid() else QColor(Qt.white))
        self.opacity = QSpinBox()
        self.opacity.setRange(0, 100)
        self.opacity.valueChanged.connect(self.subtitle.set_background_opacity)
        self.overlay_button = QPushButton()
        self.overlay_button.clicked.connect(self.toggle_overlay)
        self.position_button = QPushButton()
        self.position_button.setCheckable(True)
        self.position_button.toggled.connect(self.adjust_position)
        self.export_button = QPushButton()
        self.export_button.clicked.connect(self.export)
        self.status = QLabel()
        self.current = QLabel()
        self.current.setTextFormat(Qt.PlainText)
        self.current.setWordWrap(True)
        self.history = QTextEdit()
        self.history.setReadOnly(True)
        self.bilingual.toggled.connect(self.change_bilingual)
        self.single_caption.toggled.connect(self.change_single_caption)
        layout = QVBoxLayout(self)
        mode_row = QHBoxLayout()
        self.mode_label = QLabel()
        for control in (self.mode_label, self.mode_picker, self.provider, self.api_settings):
            mode_row.addWidget(control)
        mode_row.addStretch()
        layout.addLayout(mode_row)
        settings_row = QHBoxLayout()
        for control in (self.direction_label, self.direction_picker,
                        self.language_label, self.language_picker):
            settings_row.addWidget(control)
        settings_row.addStretch()
        layout.addLayout(settings_row)
        for widgets in [
            [self.ports, self.refresh, self.choose, self.run_button],
            [self.bilingual, self.single_caption, self.overlay_button, self.position_button,
             self.font_family_label, self.font_family, self.font_size, self.font_color_button, self.opacity],
            [self.record, self.filter_profanity, self.export_button],
        ]:
            row = QHBoxLayout()
            for item in widgets:
                row.addWidget(item)
            layout.addLayout(row)
        for item in [self.status, self.current, self.history]:
            layout.addWidget(item)
        self.retranslate_ui()
        self.refresh_ports()

    def change_language(self, index):
        language = self.language_picker.itemData(index)
        if not language or language == self.language:
            return
        self.language = normalize_language(language)
        self.settings.setValue("ui/language", self.language)
        self.subtitle.set_language(self.language)
        self.retranslate_ui()

    def change_direction(self, index):
        direction = normalize_direction(self.direction_picker.itemData(index))
        if direction == self.direction:
            return
        self.direction = direction
        self.settings.setValue("translation/direction", self.direction)
        self._display_status(message("direction_changed", direction=direction), False)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(translate(self.language, "window_title"))
        self.mode_label.setText(translate(self.language, "processing_mode"))
        mode_text = {
            "local": ("local_mode", "local_hint"),
            "cloud": ("cloud_mode", "cloud_hint"),
            "hybrid": ("hybrid_mode", "hybrid_hint"),
        }
        for key, button in self.modes.items():
            label, hint = mode_text[key]
            button.setText(translate(self.language, label))
            button.setToolTip(translate(self.language, hint))
        self.provider.setAccessibleName(translate(self.language, "cloud_provider"))
        for index in range(self.provider.count()):
            self.provider.setItemText(index, backend_label(self.language, self.provider.itemData(index)))
        self.language_label.setText(translate(self.language, "language"))
        self.direction_label.setText(translate(self.language, "translation_direction"))
        for index in range(self.direction_picker.count()):
            self.direction_picker.setItemText(
                index, direction_label(self.language, self.direction_picker.itemData(index))
            )
        self.refresh.setText(translate(self.language, "refresh_ports"))
        self.choose.setText(translate(self.language, "open_wav"))
        self.record.setText(translate(self.language, "save_debug_wav"))
        self.bilingual.setText(translate(self.language, "bilingual"))
        self.single_caption.setText(translate(self.language, "single_caption"))
        self.filter_profanity.setText(translate(self.language, "filter_profanity"))
        self.font_family_label.setText(translate(self.language, "font_family"))
        self.font_size.setPrefix(translate(self.language, "font_size_prefix"))
        self.font_color_button.setText(translate(self.language, "font_color"))
        self.opacity.setPrefix(translate(self.language, "background_prefix"))
        self.opacity.setSuffix("%")
        self.overlay_button.setText(translate(self.language, "subtitle_window"))
        self.export_button.setText(translate(self.language, "export_subtitles"))
        self.position_button.setText(
            translate(self.language, "lock_position" if self.position_button.isChecked() else "adjust_position")
        )
        self.run_button.setText(translate(self.language, "stop" if self.session else "connect"))
        self.subtitle.set_language(self.language)
        self.update_mode_controls()
        self._display_status(self.last_status, self.status_has_backend)
        self._update_font_color_tooltip()

    def _display_status(self, value, with_backend):
        key = status_key(value)
        if key and not isinstance(value, StatusMessage):
            value = message(key)
        self.last_status = value
        self.status_has_backend = with_backend
        text = render(self.language, value)
        if with_backend:
            text = f"{backend_label(self.language, self.active_backend)}  ·  {text}"
        self.status.setText(text)

    def _update_font_color_tooltip(self):
        self.font_color_button.setToolTip(
            f"{translate(self.language, 'font_color_title')} {self.subtitle.text_color.name().upper()}"
        )

    def selected_mode(self):
        return next(key for key, button in self.modes.items() if button.isChecked())

    def selected_backend(self):
        mode = self.selected_mode()
        return self.provider.currentData() if mode == "cloud" else mode

    def mode_toggled(self, checked):
        if checked:
            self.update_mode_controls()

    def update_mode_controls(self):
        mode = self.selected_mode()
        self.settings.setValue("processing/mode", mode)
        self.settings.setValue("cloud/provider", self.provider.currentData())
        self.provider.setVisible(mode == "cloud")
        self.provider.setEnabled(mode == "cloud" and self.session is None)
        self.direction_picker.setEnabled(self.session is None)
        self.api_settings.setVisible(mode != "local")
        self.api_settings.setEnabled(mode != "local" and self.session is None)
        self.api_settings.setText(
            translate(self.language, "doubao_api_settings" if mode == "hybrid" else "api_settings")
        )

    def configure_api(self):
        backend = self.selected_backend()
        provider = credential_provider(backend)
        dialog = CredentialDialog(backend, self.provider_credentials.get(provider), self)
        dialog.set_language(self.language)
        if dialog.exec():
            if dialog.values is None:
                self.provider_credentials.pop(provider, None)
                self._display_status(
                    message("credentials_cleared", backend=backend_label(self.language, backend)), False
                )
            else:
                self.provider_credentials[provider] = dialog.values
                scope = translate(
                    self.language, "remembered" if dialog.remember.isChecked() else "session_only"
                )
                self._display_status(
                    message(
                        "credentials_set",
                        backend=backend_label(self.language, backend),
                        scope=scope,
                    ),
                    False,
                )
        dialog.deleteLater()

    def set_font(self, size):
        family = self.font_family.currentFont().family() if hasattr(self, "font_family") else "Microsoft YaHei UI"
        self.subtitle.setFont(QFont(family, size))
        self.subtitle.fit_caption()

    def set_font_family(self, family, *, save=True):
        font = self.subtitle.font()
        font.setFamily(family)
        self.subtitle.setFont(font)
        if save:
            self.settings.setValue("subtitle/fontFamily", family)
        self.subtitle.fit_caption()
        self.subtitle.update()

    def preview_font_color(self, color):
        self.subtitle.set_text_color(color)
        swatch = QPixmap(18, 18)
        swatch.fill(Qt.gray)
        with QPainter(swatch) as painter:
            painter.fillRect(1, 1, 16, 16, self.subtitle.text_color)
        self.font_color_button.setIcon(QIcon(swatch))
        self._update_font_color_tooltip()

    def choose_font_color(self):
        original = self.subtitle.text_color
        dialog = QColorDialog(original, self)
        dialog.setWindowTitle(translate(self.language, "font_color_title"))
        dialog.setOption(QColorDialog.DontUseNativeDialog)
        dialog.currentColorChanged.connect(self.preview_font_color)
        if dialog.exec():
            color = dialog.selectedColor()
            self.settings.setValue("subtitle/textColor", color.name())
        else:
            color = original
        self.preview_font_color(color)
        dialog.deleteLater()

    def adjust_position(self, enabled):
        self.subtitle.set_adjusting(enabled)
        self.position_button.setText(
            translate(self.language, "lock_position" if enabled else "adjust_position")
        )

    def toggle_overlay(self):
        visible = self.subtitle.isVisible()
        if visible:
            self.position_button.setChecked(False)
        self.subtitle.setVisible(not visible)

    def refresh_ports(self):
        current = self.ports.currentText().strip()
        self.file = ""
        self.ports.clear()
        ports = list(comports())
        ports.sort(key=self._port_sort_key)
        for port in ports:
            self.ports.addItem(port.device)
            description = port.description or port.hwid or ""
            if description:
                self.ports.setItemData(self.ports.count() - 1, description, Qt.ToolTipRole)
        preferred = self.settings.value("port", "") or current
        index = self.ports.findText(preferred)
        if index >= 0:
            self.ports.setCurrentIndex(index)
        self.ports.lineEdit().setPlaceholderText(translate(self.language, "bluetooth_placeholder"))

    @staticmethod
    def _port_sort_key(port):
        match = re.search(r"(\d+)$", port.device or "")
        number = int(match.group(1)) if match else 10_000
        bluetooth = "BTHENUM" in (port.hwid or "").upper()
        return (not bluetooth, number, port.device or "")

    def choose_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, translate(self.language, "wav_dialog_title"), "", translate(self.language, "wav_filter")
        )
        if path:
            self.file = path
            self.ports.setEditText(path)
            self.toggle()

    def toggle(self):
        if self.session:
            self.session.stop.set()
            self.run_button.setEnabled(False)
            self._display_status(message("ending_session"), False)
            return
        source = self.ports.currentText().strip()
        if not source:
            return
        is_file = source == self.file
        backend = self.selected_backend()
        try:
            credentials = validate_backend(
                backend,
                self.provider_credentials.get(credential_provider(backend)),
                language=self.language,
            )
        except ValueError as exc:
            self._display_status(str(exc), False)
            return
        if not is_file:
            self.settings.setValue("port", source)
        self.pending_reset = True
        self.active_backend = backend
        self.session = Session(
            source,
            is_file,
            self.record.isChecked(),
            self.events.status.emit,
            self.events.caption.emit,
            backend=backend,
            credentials=credentials,
            language=self.language,
            direction=self.direction,
        )
        self.run_button.setText(translate(self.language, "stop"))
        for widget in [self.choose, self.refresh, self.ports, self.record, self.mode_picker,
                       self.provider, self.api_settings, self.direction_picker]:
            widget.setEnabled(False)
        self.thread = Thread(target=self.work, daemon=True)
        self.thread.start()

    def work(self):
        try:
            self.session.run()
            self.events.done.emit(message("session_done"))
        except Exception as exc:
            self.events.done.emit(message("session_failed", error=str(exc) or type(exc).__name__))

    def status_update(self, value):
        if self.pending_reset and status_key(value) == "model_ready":
            self.pending_reset = False
            self.rows.clear()
            self.current_pair = None
            self.projected.clear()
            self.skipped_drafts.clear()
            self.read_timer.stop()
            self.history.clear()
            self.final_starts.clear()
            self.display_start = -1
            self.subtitle.set_caption_text("")
            self.current.clear()
            self.subtitle.show()
        self._display_status(value, True)

    def show_caption(self, start, end, zh, en, final):
        if start in self.final_starts:
            return
        previous = self.projected.get(start)
        if self.active_backend == "hybrid" and previous and not final:
            # A provider can confirm just the beginning of a local preview
            # while it is still reviewing the rest of that same audio.
            prefix = re.sub(r"[\s，。！？；,;!?]+", "", zh).rstrip(".")
            prior = re.sub(r"[\s，。！？；,;!?]+", "", previous.source).rstrip(".")
            if prefix and len(prefix) < len(prior) and prior.startswith(prefix):
                return
        if final:
            prior = max((key for key, row in self.projected.items() if row.final), default=None)
            if prior is not None and start > prior:
                prior_row = self.projected[prior]
                if prior_row.read_until is not None:
                    # Keep the preceding line through the handover even when a
                    # short reply after a long pause arrives directly as final.
                    prior_row.read_until = max(prior_row.read_until, monotonic() + 2.0)
            self.final_starts.add(start)
            self.skipped_drafts.discard(start)
            self.rows.append((start, end, zh, en))
            self.history.moveCursor(self.history.textCursor().MoveOperation.End)
            self.history.insertPlainText(self.history_entry(zh, en))
            if len(self.rows) > 1 and self.rows[-2][0] > start:
                self.rows.sort(key=lambda row: row[0])
                self.history.setPlainText("".join(self.history_entry(row[2], row[3]) for row in self.rows))
                self.history.moveCursor(self.history.textCursor().MoveOperation.End)
        elif start in self.skipped_drafts:
            return
        # A translated final can arrive after the following ASR partial.
        independent_finals = self.active_backend != "local"
        if start >= self.display_start or (not independent_finals and end > self.display_start):
            self.display_start = start
            self.current_pair = (zh, en)
        elif not final and (not independent_finals or (not en and start not in self.projected)):
            return
        # The session has already decided which draft to publish. Both live
        # views consume that update, including revisions to the current phrase.
        if zh or en:
            deadline = None
            if not final and previous and reading_text(previous.english) == reading_text(en):
                if not self.bilingual.isChecked() or reading_text(previous.source) == reading_text(zh):
                    deadline = previous.read_until
            self.projected[start] = ProjectedCaption(zh, en, final, deadline, self.direction)
        self.refresh_current_caption()

    def refresh_current_caption(self):
        if self.current_pair is not None:
            zh, en = self.display_text(*self.current_pair, self.projected.get(self.display_start))
            self.current.setText("\n".join(filter(None, (zh, en))))
        self.refresh_projection()

    def display_text(self, source, english, projected):
        source, english = profanity.caption_text(source, english, self.filter_profanity.isChecked())
        if self.active_backend == "hybrid" and projected is not None and not projected.final and english:
            english = "[Draft] " + english
        return source, english

    def change_bilingual(self, enabled):
        self.settings.setValue("subtitle/bilingual", enabled)
        self.refresh_current_caption()

    def change_single_caption(self, enabled):
        self.settings.setValue("subtitle/singleCaption", enabled)
        self.subtitle.setWordWrap(not enabled)
        self.refresh_projection()
        self.subtitle.fit_caption()
        self.subtitle.update()

    def projection_text(self, row, bilingual):
        zh, en = self.display_text(row.source, row.english, row)
        lines = [en] if en else []
        if bilingual and zh:
            if self.direction == "en-zh":
                lines.append(zh)
            else:
                lines.append(zh if not en or HAN.search(zh) else en)
        if self.single_caption.isChecked():
            lines = [" ".join(line.split()) for line in lines]
        return "\n".join(lines)

    def refresh_projection(self):
        now = monotonic()
        starts = sorted(self.projected)
        # In English-only mode the last translation stays up while a new
        # utterance has only source text. Keep it available on language toggles.
        last_english = next((key for key in reversed(starts) if self.projected[key].english), None)
        bilingual = self.bilingual.isChecked()
        eligible = [key for key in starts if bilingual or self.projected[key].english]
        latest = eligible[-1] if eligible else None
        if self.single_caption.isChecked():
            # Keep the source and translation on the same audio key. Retain the
            # last final as well so switching back to the reading layout is immediate.
            last_final = next((key for key in reversed(starts) if self.projected[key].final), None)
            for key in starts:
                if key not in (starts[-1], last_english, last_final):
                    del self.projected[key]
            self.read_timer.stop()
            text = self.projection_text(self.projected[latest], bilingual) if latest is not None else ""
            self.subtitle.set_caption_text(text)
            return
        # Reserve two positions for finals. A waiting final starts its clock
        # only when a position opens, even if its draft was already visible.
        finals = [key for key in eligible if self.projected[key].final]
        showing = [key for key in finals if self.projected[key].read_until is not None
                   and self.projected[key].read_until > now]
        waiting = [key for key in finals if self.projected[key].read_until is None]
        free_slots = max(0, 2 - len(showing))
        showing.extend(waiting[:free_slots])
        last_final = finals[-1] if finals else None
        pinned_final = last_final if len(waiting) <= free_slots else None
        if last_final is not None and len(showing) < 2 and last_final not in showing:
            showing.append(last_final)

        # Drafts can update immediately in the remaining space. Their arrival
        # never displaces the last completed translation or a protected final.
        drafts = [key for key in eligible if not self.projected[key].final and
                  (key == latest or self.projected[key].read_until is None or self.projected[key].read_until > now)]
        draft_slots = max(1, 3 - len(showing))
        visible = showing + drafts[-draft_slots:]
        for key in drafts[:-draft_slots]:
            if key != last_english:
                self.skipped_drafts.add(key)
                del self.projected[key]
        blocks = []
        expiries = []
        for key in sorted(self.projected):
            row = self.projected[key]
            if key not in visible:
                if (row.read_until is not None and row.read_until <= now
                        and (row.final or now - row.read_until > 30)
                        and key not in (last_final, last_english, starts[-1])):
                    del self.projected[key]
                continue
            if row.read_until is None:
                row.read_until = now + row.reading_seconds(bilingual)
            block = self.projection_text(row, bilingual)
            if block:
                blocks.append(block)
                if row.read_until > now and key != (pinned_final if row.final else latest):
                    expiries.append(row.read_until)
        self.subtitle.set_caption_text("\n\n".join(blocks))
        if expiries:
            self.read_timer.start(max(1, ceil((min(expiries) - now) * 1000)))
        else:
            self.read_timer.stop()

    def history_entry(self, zh, en):
        return "\n".join(profanity.caption_text(zh, en, self.filter_profanity.isChecked())) + "\n\n"

    def change_profanity_filter(self, enabled):
        self.settings.setValue(profanity.SETTING, enabled)
        self.refresh_current_caption()
        self.history.setPlainText("".join(self.history_entry(zh, en) for _, _, zh, en in self.rows))
        self.history.moveCursor(self.history.textCursor().MoveOperation.End)

    def complete(self, message):
        self.session = None
        self.pending_reset = False
        self.status_update(message)
        self.run_button.setText(translate(self.language, "connect"))
        for widget in [
            self.choose,
            self.refresh,
            self.ports,
            self.record,
            self.run_button,
            self.mode_picker,
        ]:
            widget.setEnabled(True)
        self.update_mode_controls()
        if getattr(self, "closing", False):
            self.close()

    def export(self):
        if not self.rows:
            self._display_status(message("no_final_captions"), False)
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            translate(self.language, "save_subtitle_title"),
            "captions.srt",
            f"{translate(self.language, 'srt_filter')};;{translate(self.language, 'txt_filter')}",
        )
        if not path:
            return
        rows = []
        for i, (a, b, zh, en) in enumerate(self.rows, 1):
            zh, en = profanity.caption_text(zh, en, self.filter_profanity.isChecked())
            rows.append(
                f"{i}\n{timestamp(a)} --> {timestamp(b)}\n{en}\n"
                if path.lower().endswith(".srt")
                else f"{zh}\n{en}\n"
            )
        try:
            Path(path).write_text("\n".join(rows), encoding="utf-8-sig")
        except OSError as exc:
            self._display_status(str(exc), False)

    def closeEvent(self, event):
        if self.session:
            self.closing = True
            self.session.stop.set()
            event.ignore()
        else:
            self.read_timer.stop()
            if self.subtitle.adjusting:
                self.subtitle.save_position()
            self.subtitle.close()
            event.accept()


def main():
    app = QApplication(sys.argv)
    direction_override = None
    for index, argument in enumerate(sys.argv):
        if argument.startswith("--direction="):
            direction_override = argument.split("=", 1)[1]
        elif argument == "--direction" and index + 1 < len(sys.argv):
            direction_override = sys.argv[index + 1]
    window = Window(direction_override)
    window.show()
    if "--connect" in sys.argv and window.ports.currentText().strip():
        window.toggle()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
