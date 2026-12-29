from __future__ import annotations

import asyncio
import mimetypes
from urllib.parse import urldefrag, urlsplit

CapturedResource = tuple[bytes, str]


class BrowserResponseCollector:
    """Collect visual resources observed by the real Playwright page.

    Capturing successful browser responses avoids a second network request for
    resources that were already loaded during rendering. Missing references can
    still be fetched later by AssetEmbedder through the browser context request
    client.
    """

    def __init__(
        self,
        *,
        keep_scripts: bool,
        max_asset_bytes: int = 50 * 1024 * 1024,
        max_total_bytes: int = 150 * 1024 * 1024,
        max_resources: int = 400,
    ) -> None:
        self.keep_scripts = keep_scripts
        self.max_asset_bytes = max_asset_bytes
        self.max_total_bytes = max_total_bytes
        self.max_resources = max_resources
        self.resources: dict[str, CapturedResource] = {}
        self.warnings: list[str] = []
        self._pending: set[asyncio.Task[None]] = set()
        self._inflight_urls: set[str] = set()
        self._resource_count = 0
        self._total_bytes = 0
        self._limit_warning_added = False

    def attach(self, page: object) -> None:
        """Start observing responses on a Playwright Page."""
        page.on("response", self._on_response)  # type: ignore[attr-defined]

    def _on_response(self, response: object) -> None:
        task = asyncio.create_task(self._capture_response(response))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def drain(self) -> None:
        """Wait until every response body observed so far has been processed."""
        while self._pending:
            await asyncio.gather(*tuple(self._pending), return_exceptions=True)

    async def _capture_response(self, response: object) -> None:
        url_keys: tuple[str, ...] = ()
        claimed_urls = False
        try:
            status = int(getattr(response, "status"))
            if status < 200 or status >= 300:
                return

            request = getattr(response, "request")
            request_url = str(getattr(request, "url"))
            response_url = str(getattr(response, "url"))
            resource_type = str(getattr(request, "resource_type", "")).lower()
            url_keys = tuple(dict.fromkeys(_cache_key(url) for url in (response_url, request_url)))
            if not any(url_keys):
                return

            if any(urlsplit(key).scheme.lower() not in {"http", "https"} for key in url_keys):
                return

            # Redirects can give one response both a requested URL and a final URL.
            # Reuse an existing body for either alias instead of storing it twice.
            existing = next((self.resources[key] for key in url_keys if key in self.resources), None)
            if existing is not None:
                for key in url_keys:
                    self.resources.setdefault(key, existing)
                return

            # Several response events for the same URL can overlap while their
            # bodies are being read. Claim all aliases before the first await.
            if any(key in self._inflight_urls for key in url_keys):
                return
            self._inflight_urls.update(url_keys)
            claimed_urls = True

            headers = getattr(response, "headers", {}) or {}
            content_type = str(headers.get("content-type", "")).split(";", 1)[0].strip().lower()
            inferred_type = _guess_content_type(response_url)
            mime_type = content_type or inferred_type
            if content_type in {"application/octet-stream", "binary/octet-stream"}:
                mime_type = inferred_type or content_type

            if not _is_worth_capturing(mime_type, resource_type, self.keep_scripts):
                return

            declared_size = _content_length(headers)
            if declared_size > self.max_asset_bytes:
                self._add_warning_once(f"Kaynak boyut sınırını aştığı için ağ önbelleğine alınmadı: {response_url}")
                return

            body = await response.body()  # type: ignore[attr-defined]
            if not body:
                return
            if len(body) > self.max_asset_bytes:
                self._add_warning_once(f"Kaynak boyut sınırını aştığı için ağ önbelleğine alınmadı: {response_url}")
                return
            if self._total_bytes + len(body) > self.max_total_bytes:
                self._add_warning_once("Ağ kaynakları için toplam bellek sınırına ulaşıldı; kalan kaynaklar gerektiğinde yeniden istenecek.")
                return
            if self._resource_count >= self.max_resources:
                self._add_warning_once("Ağ kaynak sayısı sınırına ulaşıldı; kalan kaynaklar gerektiğinde yeniden istenecek.")
                return

            self._total_bytes += len(body)
            self._resource_count += 1
            resource = (bytes(body), mime_type or "application/octet-stream")
            for key in url_keys:
                self.resources.setdefault(key, resource)
        except Exception:
            # Navigation responses can be cancelled while the page is closing.
            # A failed response-body read must not fail the entire capture.
            return
        finally:
            if claimed_urls:
                self._inflight_urls.difference_update(url_keys)

    def _add_warning_once(self, message: str) -> None:
        if not self._limit_warning_added:
            self.warnings.append(message)
            self._limit_warning_added = True


def _cache_key(url: str) -> str:
    return urldefrag(url.strip()).url


def _content_length(headers: dict[str, str]) -> int:
    try:
        return max(0, int(headers.get("content-length", "0")))
    except (TypeError, ValueError):
        return 0


def _guess_content_type(url: str) -> str:
    guessed, _encoding = mimetypes.guess_type(urlsplit(url).path)
    return guessed or ""


def _is_worth_capturing(mime_type: str, resource_type: str, keep_scripts: bool) -> bool:
    mime = mime_type.lower()
    if mime.startswith("image/") or mime.startswith("font/") or "font" in mime:
        return True
    if mime in {"text/css", "application/css"} or "text/css" in mime:
        return True
    if resource_type in {"image", "font", "stylesheet"}:
        return True
    if keep_scripts and ("javascript" in mime or resource_type == "script"):
        return True
    return False
