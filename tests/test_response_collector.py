from __future__ import annotations

import asyncio

import pytest

from webpagekeep.services.response_collector import BrowserResponseCollector


class FakeRequest:
    def __init__(self, url: str, resource_type: str) -> None:
        self.url = url
        self.resource_type = resource_type


class FakeResponse:
    def __init__(
        self,
        url: str,
        body: bytes,
        *,
        content_type: str,
        status: int = 200,
        resource_type: str = "other",
        content_length: str | None = None,
    ) -> None:
        self.url = url
        self.request = FakeRequest(url, resource_type)
        self.status = status
        self.headers = {"content-type": content_type}
        if content_length is not None:
            self.headers["content-length"] = content_length
        self._body = body

    async def body(self) -> bytes:
        return self._body


class FakePage:
    def __init__(self) -> None:
        self.handlers = {}

    def on(self, event: str, callback) -> None:
        self.handlers[event] = callback

    def emit(self, event: str, response: FakeResponse) -> None:
        self.handlers[event](response)


@pytest.mark.asyncio
async def test_collector_captures_stylesheets_fonts_images_and_optional_scripts():
    page = FakePage()
    collector = BrowserResponseCollector(keep_scripts=True)
    collector.attach(page)

    page.emit(
        "response",
        FakeResponse(
            "https://cdn.example/site.css#top",
            b"body{color:black}",
            content_type="text/css; charset=utf-8",
            resource_type="stylesheet",
        ),
    )
    page.emit(
        "response",
        FakeResponse(
            "https://cdn.example/font.woff2?v=1",
            b"font-data",
            content_type="font/woff2",
            resource_type="font",
        ),
    )
    page.emit(
        "response",
        FakeResponse(
            "https://cdn.example/photo.webp",
            b"image-data",
            content_type="image/webp",
            resource_type="image",
        ),
    )
    page.emit(
        "response",
        FakeResponse(
            "https://cdn.example/app.js",
            b"console.log('ready')",
            content_type="text/javascript",
            resource_type="script",
        ),
    )
    page.emit(
        "response",
        FakeResponse(
            "https://cdn.example/api.json",
            b'{"private":"not an asset"}',
            content_type="application/json",
            resource_type="xhr",
        ),
    )

    await collector.drain()

    assert "https://cdn.example/site.css" in collector.resources
    assert "https://cdn.example/font.woff2?v=1" in collector.resources
    assert "https://cdn.example/photo.webp" in collector.resources
    assert "https://cdn.example/app.js" in collector.resources
    assert "https://cdn.example/api.json" not in collector.resources


@pytest.mark.asyncio
async def test_collector_skips_scripts_when_script_retention_is_disabled():
    page = FakePage()
    collector = BrowserResponseCollector(keep_scripts=False)
    collector.attach(page)
    page.emit(
        "response",
        FakeResponse(
            "https://cdn.example/app.js",
            b"console.log('ready')",
            content_type="text/javascript",
            resource_type="script",
        ),
    )
    await collector.drain()
    assert collector.resources == {}


@pytest.mark.asyncio
async def test_collector_respects_asset_and_total_size_limits():
    page = FakePage()
    collector = BrowserResponseCollector(
        keep_scripts=False,
        max_asset_bytes=5,
        max_total_bytes=9,
    )
    collector.attach(page)

    page.emit(
        "response",
        FakeResponse(
            "https://cdn.example/too-large.png",
            b"123456",
            content_type="image/png",
            resource_type="image",
        ),
    )
    await collector.drain()
    page.emit(
        "response",
        FakeResponse(
            "https://cdn.example/a.png",
            b"1234",
            content_type="image/png",
            resource_type="image",
        ),
    )
    await collector.drain()
    page.emit(
        "response",
        FakeResponse(
            "https://cdn.example/b.png",
            b"56789",
            content_type="image/png",
            resource_type="image",
        ),
    )
    await collector.drain()
    page.emit(
        "response",
        FakeResponse(
            "https://cdn.example/c.png",
            b"xx",
            content_type="image/png",
            resource_type="image",
        ),
    )
    await collector.drain()

    assert "https://cdn.example/too-large.png" not in collector.resources
    assert "https://cdn.example/a.png" in collector.resources
    assert "https://cdn.example/b.png" in collector.resources
    assert "https://cdn.example/c.png" not in collector.resources
    assert len(collector.warnings) == 1


@pytest.mark.asyncio
async def test_collector_redirect_aliases_count_as_one_resource():
    page = FakePage()
    collector = BrowserResponseCollector(
        keep_scripts=False,
        max_resources=1,
    )
    collector.attach(page)
    response = FakeResponse(
        "https://cdn.example/final.png",
        b"image-bytes",
        content_type="image/png",
        resource_type="image",
    )
    response.request.url = "https://origin.example/image.png"
    page.emit("response", response)
    await collector.drain()

    assert "https://origin.example/image.png" in collector.resources
    assert "https://cdn.example/final.png" in collector.resources
    assert collector._resource_count == 1

    page.emit(
        "response",
        FakeResponse(
            "https://cdn.example/second.png",
            b"another-image",
            content_type="image/png",
            resource_type="image",
        ),
    )
    await collector.drain()
    assert "https://cdn.example/second.png" not in collector.resources
    assert any("kaynak sayısı sınırına" in warning for warning in collector.warnings)


@pytest.mark.asyncio
async def test_collector_deduplicates_overlapping_response_events():
    page = FakePage()
    collector = BrowserResponseCollector(keep_scripts=False)
    collector.attach(page)

    entered = asyncio.Event()
    release = asyncio.Event()

    class SlowResponse(FakeResponse):
        body_calls = 0

        async def body(self) -> bytes:
            self.body_calls += 1
            entered.set()
            await release.wait()
            return self._body

    first = SlowResponse(
        "https://cdn.example/shared.png",
        b"shared-image",
        content_type="image/png",
        resource_type="image",
    )
    second = SlowResponse(
        "https://cdn.example/shared.png",
        b"shared-image",
        content_type="image/png",
        resource_type="image",
    )

    page.emit("response", first)
    await entered.wait()
    page.emit("response", second)
    await asyncio.sleep(0)
    release.set()
    await collector.drain()

    assert first.body_calls == 1
    assert second.body_calls == 0
    assert collector._resource_count == 1
    assert collector._total_bytes == len(b"shared-image")
