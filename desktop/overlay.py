from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter
from PySide6.QtWidgets import QLabel, QSizeGrip, QVBoxLayout
from .i18n import DEFAULT_LANGUAGE, translate


class SubtitleOverlay(QLabel):
    def __init__(self, settings, language=DEFAULT_LANGUAGE):
        super().__init__()
        self.settings = settings
        self.language = language
        self.drag_offset = None
        self.adjusting = False
        self.base_geometry = None
        self.background_opacity = 0
        self.text_color = QColor(Qt.white)
        self.outline_color = Qt.black
        self.setWindowTitle(translate(language, "subtitle_window"))
        self.setWindowFlags(
            Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(True)
        self.setMinimumSize(220, 64)
        self.resize(760, 160)
        self.grip = QSizeGrip(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.addWidget(self.grip, alignment=Qt.AlignRight | Qt.AlignBottom)
        self.grip.hide()

        geometry = settings.value("subtitle/geometry")
        if not geometry or not self.restoreGeometry(geometry):
            area = self.screen().availableGeometry()
            self.resize(min(self.width(), area.width()), min(self.height(), area.height()))
            self.move(area.center().x() - self.width() // 2,
                      area.bottom() - self.height() - area.height() // 20)

    def set_language(self, language):
        self.language = language
        self.setWindowTitle(translate(language, "subtitle_window"))
        self.update()

    def save_position(self):
        self.settings.setValue("subtitle/geometry", self.saveGeometry())

    def set_caption_text(self, text):
        if self.text() != text:
            self.setText(text)
            self.fit_caption()

    def fit_caption(self):
        if self.adjusting:
            return
        if not self.wordWrap():
            if self.base_geometry is not None:
                self.setGeometry(self.base_geometry)
                self.base_geometry = None
            return
        # Expand towards the top of the slide and keep the user's original
        # placement for the next short subtitle or a manual resize.
        base = self.base_geometry if self.base_geometry is not None else self.geometry()
        screen = self.screen().availableGeometry()
        width = max(1, base.width() - 24)
        bounds = self.fontMetrics().boundingRect(QRect(0, 0, width, 0), Qt.TextWordWrap, self.text())
        height = min(screen.height(), max(base.height(), bounds.height() + 12))
        if height > base.height():
            self.base_geometry = base
            top = max(screen.top(), min(base.bottom(), screen.bottom()) - height + 1)
            self.setGeometry(base.x(), top, base.width(), height)
        elif self.base_geometry is not None:
            self.setGeometry(base)
            self.base_geometry = None

    def set_adjusting(self, enabled):
        if enabled == self.adjusting:
            return
        if enabled and self.base_geometry is not None:
            self.setGeometry(self.base_geometry)
            self.base_geometry = None
        if not enabled:
            self.save_position()
        geometry = self.geometry()
        self.adjusting = enabled
        self.drag_offset = None
        self.setWindowFlag(Qt.WindowTransparentForInput, not enabled)
        self.setGeometry(geometry)
        self.grip.setVisible(enabled)
        self.setCursor(Qt.OpenHandCursor if enabled else Qt.ArrowCursor)
        self.show()
        self.fit_caption()
        self.update()

    def set_background_opacity(self, percent):
        self.background_opacity = round(255 * percent / 100)
        self.update()

    def set_text_color(self, color):
        self.text_color = QColor(color)
        self.text_color.setAlpha(255)
        # Pick the higher-contrast outline using the relative luminance of sRGB.
        r, g, b = (
            c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
            for c in self.text_color.getRgbF()[:3]
        )
        luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b
        black_contrast = (luminance + 0.05) / 0.05
        white_contrast = 1.05 / (luminance + 0.05)
        self.outline_color = Qt.black if black_contrast >= white_contrast else Qt.white
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        area = self.rect().adjusted(12, 6, -12, -6)
        if self.adjusting:
            # A painted surface also accepts drags between letters on Windows.
            painter.fillRect(self.rect(), QColor(28, 34, 40, 110))
            painter.setPen(Qt.white)
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        text = self.text() or (translate(self.language, "drag_subtitle") if self.adjusting else "")
        if not text:
            return
        flags = Qt.AlignCenter
        if self.wordWrap():
            flags |= Qt.TextWordWrap
        # Shrink only this paint when a line or a block exceeds the window.
        font = painter.font()
        while font.pointSize() > 1:
            bounds = QFontMetrics(font).boundingRect(area, flags, text)
            if bounds.height() <= area.height() and bounds.width() <= area.width():
                break
            font.setPointSize(font.pointSize() - 1)
        painter.setFont(font)
        if self.background_opacity:
            bounds = painter.boundingRect(area, flags, text).adjusted(-6, -3, 6, 3)
            painter.fillRect(bounds, QColor(0, 0, 0, self.background_opacity))
        painter.setPen(self.outline_color)
        for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2),
                       (-1, -1), (1, -1), (-1, 1), (1, 1)):
            painter.drawText(area.translated(dx, dy), flags, text)
        painter.setPen(self.text_color)
        painter.drawText(area, flags, text)

    def mousePressEvent(self, event):
        if self.adjusting and event.button() == Qt.LeftButton:
            self.drag_offset = event.globalPosition().toPoint() - self.pos()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.drag_offset is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self.drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.drag_offset is not None and event.button() == Qt.LeftButton:
            self.drag_offset = None
            self.setCursor(Qt.OpenHandCursor)
            self.save_position()
            event.accept()
            return
        super().mouseReleaseEvent(event)
