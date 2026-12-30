from __future__ import annotations

import asyncio

from PySide6.QtCore import QThread, Signal

from webpagekeep.domain.models import CaptureOptions, CaptureResult
from webpagekeep.services.capture_service import capture_page
from webpagekeep.services.preview_selector import PreviewCancelledError


class CaptureWorker(QThread):
    """Run the asynchronous capture service outside the GUI thread."""

    progress = Signal(str)
    succeeded = Signal(object)
    failed = Signal(str)
    cancelled = Signal(str)

    def __init__(self, options: CaptureOptions, parent=None) -> None:
        super().__init__(parent)
        self._options = options

    def run(self) -> None:
        try:
            result: CaptureResult = asyncio.run(
                capture_page(self._options, progress=self.progress.emit)
            )
        except PreviewCancelledError as exc:
            self.cancelled.emit(str(exc))
        except Exception as exc:
            self.failed.emit(str(exc))
        else:
            self.succeeded.emit(result)
