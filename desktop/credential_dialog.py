from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from .cloud_config import BACKENDS, credential_provider, environment_credentials, validate_backend
from .credentials import CloudCredentials, read_saved, save_credentials
from .i18n import DEFAULT_LANGUAGE, backend_label, translate


class CredentialDialog(QDialog):
    def __init__(self, backend, current, parent=None, language=DEFAULT_LANGUAGE):
        super().__init__(parent)
        self.display_backend = backend
        self.backend = credential_provider(backend)
        self.language = language
        self.values = None
        self.setMinimumWidth(425)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.remember = QCheckBox()
        try:
            self.saved = read_saved(self.backend)
        except OSError as exc:
            self.saved = None
            self.remember.setEnabled(False)
            self._storage_error = str(exc)
        self.remember.setChecked(self.saved is not None)
        defaults = current or self.saved or environment_credentials(backend)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setText(defaults.api_key)
        form = QFormLayout()
        self.api_label = QLabel()
        form.addRow(self.api_label, self.key)
        self.workspace = None
        self.workspace_label = None
        if self.backend == "qwen":
            self.workspace = QLineEdit(defaults.workspace_id)
            self.workspace_label = QLabel()
            form.addRow(self.workspace_label, self.workspace)
        buttons = QDialogButtonBox()
        self.apply_button = buttons.addButton("", QDialogButtonBox.ButtonRole.AcceptRole)
        self.apply_button.setDefault(True)
        self.cancel_button = buttons.addButton("", QDialogButtonBox.ButtonRole.RejectRole)
        self.clear_button = None
        if self.saved is not None or current is not None:
            self.clear_button = QPushButton()
            buttons.addButton(self.clear_button, QDialogButtonBox.ButtonRole.ActionRole)
            self.clear_button.clicked.connect(self.clear_credentials)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.remember)
        layout.addWidget(self.message)
        layout.addWidget(buttons)
        self.set_language(language)

    def set_language(self, language):
        self.language = language
        self.setWindowTitle(f"{backend_label(language, self.display_backend)} · {translate(language, 'api_settings')}")
        self.remember.setText(translate(language, "remember_credentials"))
        self.key.setPlaceholderText(translate(language, "api_key_placeholder"))
        self.api_label.setText("API Key")
        if self.workspace_label is not None:
            self.workspace_label.setText(translate(language, "workspace_id"))
            self.workspace.setPlaceholderText(translate(language, "workspace_placeholder"))
        self.apply_button.setText(translate(language, "apply"))
        self.cancel_button.setText(translate(language, "cancel"))
        if self.clear_button is not None:
            self.clear_button.setText(translate(language, "clear_credentials"))
        if hasattr(self, "_storage_error"):
            self.message.setText(translate(language, "credential_store_error", error=self._storage_error))

    def accept(self):
        values = CloudCredentials(self.key.text().strip(), self.workspace.text().strip() if self.workspace else "")
        try:
            validate_backend(self.backend, values, language=self.language)
            if self.remember.isChecked():
                save_credentials(self.backend, values)
            elif self.saved is not None:
                save_credentials(self.backend, None)
        except (OSError, ValueError) as exc:
            self.message.setText(str(exc))
            return
        self.values = values
        super().accept()

    def clear_credentials(self):
        try:
            if self.saved is not None:
                save_credentials(self.backend, None)
        except OSError as exc:
            self.message.setText(str(exc))
            return
        self.values = None
        super().accept()
