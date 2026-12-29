from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True, slots=True)
class CaptureOptions:
    """Input options for a single page capture."""

    url: str
    output_path: Path
    keep_scripts: bool = False
    timeout_ms: int = 45_000
    viewport_width: int = 1440
    viewport_height: int = 1000


@dataclass(frozen=True, slots=True)
class CaptureResult:
    """Summary returned after a successful capture."""

    output_path: Path
    page_title: str
    final_url: str
    embedded_assets: int
    warnings: tuple[str, ...] = field(default_factory=tuple)
