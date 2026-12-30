from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


@dataclass(frozen=True, slots=True)
class CaptureOptions:
    """Input options for a single page capture."""

    url: str
    output_path: Path
    keep_scripts: bool = False
    timeout_ms: int = 45_000
    viewport_width: int = 1440
    viewport_height: int = 1000
    show_preview: bool = True


@dataclass(frozen=True, slots=True)
class CaptureResult:
    """Summary returned after a successful capture."""

    output_path: Path
    page_title: str
    final_url: str
    embedded_assets: int
    warnings: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class SelectionItem:
    """A DOM element selected by the user in the preview browser."""

    selector: str
    tag_name: str
    label: str
    is_frame: bool = False


@dataclass(frozen=True, slots=True)
class ContentSelection:
    """User-selected DOM content to include or exclude from the archive."""

    mode: Literal["include", "exclude"]
    items: tuple[SelectionItem, ...] = field(default_factory=tuple)

    @property
    def selectors(self) -> tuple[str, ...]:
        return tuple(item.selector for item in self.items)
