from __future__ import annotations

import re
from urllib.parse import urlparse


def normalize_url(value: str) -> str:
    """Normalize a user-entered web address and reject non-HTTP schemes."""

    candidate = value.strip()
    if not candidate:
        raise ValueError("Lütfen bir URL girin.")

    parsed = urlparse(candidate)
    if parsed.scheme and parsed.scheme.lower() not in {"http", "https"}:
        # Also accept a common host:port form such as localhost:8000.
        host_port = re.match(r"^[A-Za-z0-9.\-]+:\d+(?:/|$)", candidate)
        if host_port is None:
            raise ValueError("Yalnızca http:// ve https:// adresleri desteklenir.")
        candidate = f"https://{candidate}"
        parsed = urlparse(candidate)
    elif not parsed.scheme:
        candidate = f"https://{candidate}"
        parsed = urlparse(candidate)

    if not parsed.netloc or not parsed.hostname:
        raise ValueError("Geçerli bir web adresi girin.")

    return candidate
