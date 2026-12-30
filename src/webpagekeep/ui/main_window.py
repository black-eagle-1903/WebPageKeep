from __future__ import annotations

from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from webpagekeep.domain.models import CaptureOptions, CaptureResult
from webpagekeep.domain.url_utils import normalize_url
from webpagekeep.ui.capture_worker import CaptureWorker


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("WebPageKeep")
        self.resize(780, 540)
        self._worker: CaptureWorker | None = None
        self._last_output: Path | None = None
        self._capture_succeeded = False

        root = QWidget(self)
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)

        title = QLabel("WebPageKeep")
        title.setObjectName("appTitle")
        subtitle = QLabel("Sayfayı önizleyin, istediğiniz bölümleri seçin ve offline HTML olarak saklayın.")
        subtitle.setObjectName("subtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(12)

        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("https://example.com/article")
        self.url_input.setClearButtonEnabled(True)
        form.addRow("Sayfa URL’si", self.url_input)

        output_row = QHBoxLayout()
        self.output_input = QLineEdit()
        self.output_input.setPlaceholderText("Kaydedilecek .html dosyası")
        self.output_input.setClearButtonEnabled(True)
        self.browse_button = QPushButton("Gözat…")
        self.browse_button.clicked.connect(self._choose_output)
        output_row.addWidget(self.output_input, 1)
        output_row.addWidget(self.browse_button)
        form.addRow("Çıktı dosyası", output_row)
        layout.addLayout(form)

        self.keep_scripts_checkbox = QCheckBox("Script’leri de tut (gelişmiş / offline çalışma garantisi yok)")
        self.keep_scripts_checkbox.setToolTip(
            "Varsayılan olarak script etiketleri, olay işleyicileri ve javascript: bağlantıları kaldırılır. "
            "Bu seçenek dış script dosyalarını mümkün olduğunca sayfa içine alır; uzaktaki API'lere "
            "veya dinamik modüllere bağlı özellikler offline çalışmayabilir."
        )
        layout.addWidget(self.keep_scripts_checkbox)

        action_row = QHBoxLayout()
        self.capture_button = QPushButton("Önizle ve kaydet")
        self.capture_button.setObjectName("primaryButton")
        self.capture_button.clicked.connect(self._start_capture)
        self.open_folder_button = QPushButton("Son dosyanın klasörünü aç")
        self.open_folder_button.setEnabled(False)
        self.open_folder_button.clicked.connect(self._open_last_folder)
        action_row.addWidget(self.capture_button)
        action_row.addWidget(self.open_folder_button)
        action_row.addStretch(1)
        layout.addLayout(action_row)

        self.status_label = QLabel("Hazır")
        self.status_label.setObjectName("statusLabel")
        layout.addWidget(self.status_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(8)
        layout.addWidget(self.progress_bar)

        log_title = QLabel("İşlem günlüğü")
        log_title.setObjectName("sectionTitle")
        layout.addWidget(log_title)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("Yakalama adımları ve uyarılar burada görünecek.")
        layout.addWidget(self.log, 1)

        self.setStyleSheet(
            """
            QMainWindow, QWidget { background: #f4f6fa; color: #172033; }
            QLabel#appTitle { font-size: 25px; font-weight: 700; }
            QLabel#subtitle { color: #5c667a; font-size: 13px; }
            QLabel#sectionTitle { font-size: 13px; font-weight: 650; }
            QLabel#statusLabel { color: #34415a; }
            QLineEdit, QTextEdit {
                background: #ffffff; border: 1px solid #cbd3df; border-radius: 7px;
                padding: 9px; selection-background-color: #b9d1fb;
            }
            QLineEdit:focus, QTextEdit:focus { border: 1px solid #477bd1; }
            QPushButton {
                background: #e8edf5; border: 1px solid #cbd3df; border-radius: 7px;
                padding: 9px 15px; min-height: 20px;
            }
            QPushButton:hover { background: #dce5f2; }
            QPushButton:disabled { color: #8993a4; background: #edf0f5; }
            QPushButton#primaryButton { background: #245eb8; color: white; border: 0; font-weight: 650; }
            QPushButton#primaryButton:hover { background: #1e519f; }
            QProgressBar { background: #e1e6ef; border: 0; border-radius: 4px; }
            QProgressBar::chunk { background: #3978d4; border-radius: 4px; }
            QCheckBox { spacing: 8px; color: #34415a; }
            """
        )

        self.url_input.returnPressed.connect(self._start_capture)
        self._append_log("WebPageKeep başlatıldı.")

    def _choose_output(self) -> None:
        initial_path = self.output_input.text().strip() or str(self._suggest_output_path())
        filename, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "HTML dosyasını kaydet",
            initial_path,
            "HTML dosyası (*.html)",
        )
        if filename:
            if not filename.lower().endswith((".html", ".htm")):
                filename += ".html"
            self.output_input.setText(filename)

    def _suggest_output_path(self) -> Path:
        raw_url = self.url_input.text().strip()
        normalized = raw_url if "://" in raw_url else f"https://{raw_url}"
        host = urlparse(normalized).hostname or "webpage"
        safe_host = "".join(character if character.isalnum() or character in "-." else "_" for character in host)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return Path.home() / "Documents" / "WebPageKeep" / f"{safe_host}_{timestamp}.html"

    def _start_capture(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return

        try:
            url = normalize_url(self.url_input.text())
        except ValueError as exc:
            QMessageBox.warning(self, "URL geçersiz", str(exc))
            self.url_input.setFocus()
            return

        output_text = self.output_input.text().strip()
        if not output_text:
            output_text = str(self._suggest_output_path())
            self.output_input.setText(output_text)
        output_path = Path(output_text).expanduser()
        if output_path.suffix.lower() not in {".html", ".htm"}:
            output_path = output_path.with_suffix(".html")
            self.output_input.setText(str(output_path))

        options = CaptureOptions(
            url=url,
            output_path=output_path,
            keep_scripts=self.keep_scripts_checkbox.isChecked(),
        )

        self._capture_succeeded = False
        self.capture_button.setEnabled(False)
        self.browse_button.setEnabled(False)
        self.open_folder_button.setEnabled(False)
        self.progress_bar.setRange(0, 0)
        self.status_label.setText("Yakalama sürüyor…")
        self.log.clear()
        self._append_log(f"Başlandı: {url}")
        self._append_log(f"Çıktı: {output_path}")
        self._append_log(
            "Script politikası: "
            + ("script’ler tutulacak" if options.keep_scripts else "script’ler kaldırılacak")
        )

        self._worker = CaptureWorker(options, self)
        self._worker.progress.connect(self._on_progress)
        self._worker.succeeded.connect(self._on_succeeded)
        self._worker.failed.connect(self._on_failed)
        self._worker.cancelled.connect(self._on_cancelled)
        self._worker.finished.connect(self._on_worker_finished)
        self._worker.start()

    def _on_progress(self, message: str) -> None:
        self.status_label.setText(message)
        self._append_log(message)

    def _on_succeeded(self, result: CaptureResult) -> None:
        self._last_output = result.output_path
        self._capture_succeeded = True
        self.open_folder_button.setEnabled(True)
        self.status_label.setText("Yakalama tamamlandı.")
        self._append_log("")
        self._append_log(f"Başlık: {result.page_title or '(başlık yok)'}")
        self._append_log(f"Gömülen kaynak sayısı: {result.embedded_assets}")
        self._append_log(f"Kaydedildi: {result.output_path}")
        for warning in result.warnings:
            self._append_log(f"UYARI: {warning}")

        QMessageBox.information(
            self,
            "Yakalama tamamlandı",
            f"Offline HTML dosyası oluşturuldu:\n{result.output_path}\n\n"
            f"Gömülen kaynak: {result.embedded_assets}\nUyarı: {len(result.warnings)}",
        )

    def _on_failed(self, message: str) -> None:
        self.status_label.setText("Yakalama başarısız oldu.")
        self._append_log(f"HATA: {message}")
        QMessageBox.critical(self, "Yakalama başarısız", message)

    def _on_cancelled(self, message: str) -> None:
        self.status_label.setText("İşlem iptal edildi.")
        self._append_log(f"İPTAL: {message}")

    def _on_worker_finished(self) -> None:
        self.capture_button.setEnabled(True)
        self.browse_button.setEnabled(True)
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(1 if self._capture_succeeded else 0)
        # Keep the thread object referenced until Qt has emitted finished.
        if self._worker is not None:
            self._worker.deleteLater()
            self._worker = None

    def _open_last_folder(self) -> None:
        if self._last_output is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._last_output.parent)))

    def _append_log(self, message: str) -> None:
        self.log.append(message)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override name
        if self._worker is not None and self._worker.isRunning():
            QMessageBox.information(
                self,
                "İşlem devam ediyor",
                "Önizleme veya yakalama tamamlanmadan WebPageKeep kapatılamaz. "
                "İşlemi Chromium penceresindeki Vazgeç düğmesiyle sonlandırabilirsiniz.",
            )
            event.ignore()
            return
        event.accept()
