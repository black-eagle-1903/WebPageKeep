import base64

import pytest

from webpagekeep.services.asset_embedder import AssetEmbedder


class FakeResponse:
    def __init__(self, body: bytes, content_type: str = "application/octet-stream", status: int = 200):
        self._body = body
        self.headers = {"content-type": content_type}
        self.status = status
        self.ok = 200 <= status < 300

    async def body(self) -> bytes:
        return self._body


class FakeRequest:
    def __init__(self, resources: dict[str, tuple[bytes, str]]):
        self.resources = resources

    async def get(self, url: str, **_kwargs):
        resource = self.resources.get(url)
        if resource is None:
            return FakeResponse(b"not found", status=404)
        body, mime_type = resource
        return FakeResponse(body, mime_type)


@pytest.mark.asyncio
async def test_embeds_stylesheet_background_and_font_resources():
    css = b"@font-face{font-family:Test;src:url('/font.woff2')}body{background:url('/bg.png')}"
    request = FakeRequest(
        {
            "https://example.test/site.css": (css, "text/css"),
            "https://example.test/font.woff2": (b"font-bytes", "font/woff2"),
            "https://example.test/bg.png": (b"image-bytes", "image/png"),
        }
    )
    embedder = AssetEmbedder(request)

    result = await embedder.embed_document(
        '<html><head><link rel="stylesheet" href="/site.css"></head><body>OK</body></html>',
        "https://example.test/article",
        keep_scripts=False,
    )

    font_data = base64.b64encode(b"font-bytes").decode("ascii")
    image_data = base64.b64encode(b"image-bytes").decode("ascii")
    assert "<style" in result
    assert f"data:font/woff2;base64,{font_data}" in result
    assert f"data:image/png;base64,{image_data}" in result
    assert "href=\"/site.css\"" not in result
    assert embedder.embedded_count == 3


@pytest.mark.asyncio
async def test_default_policy_removes_scripts_handlers_and_javascript_links():
    embedder = AssetEmbedder(FakeRequest({}))
    result = await embedder.embed_document(
        '<html><body><button onclick="alert(1)">Run</button>'
        '<a href="javascript:alert(2)">bad</a><script>alert(3)</script></body></html>',
        "https://example.test/",
        keep_scripts=False,
    )

    assert "<script" not in result
    assert "onclick" not in result
    assert "javascript:" not in result


@pytest.mark.asyncio
async def test_keep_scripts_inlines_external_classic_script():
    request = FakeRequest({"https://example.test/app.js": (b"window.webpagekeep = true;", "text/javascript")})
    embedder = AssetEmbedder(request)
    result = await embedder.embed_document(
        '<html><head><script src="/app.js"></script></head><body></body></html>',
        "https://example.test/",
        keep_scripts=True,
    )

    assert "window.webpagekeep = true;" in result
    assert "src=\"/app.js\"" not in result


@pytest.mark.asyncio
async def test_existing_doctype_is_not_duplicated():
    embedder = AssetEmbedder(FakeRequest({}))
    result = await embedder.embed_document(
        '<!DOCTYPE html><html><head></head><body>OK</body></html>',
        "https://example.test/",
        keep_scripts=False,
    )
    assert result.lower().count("<!doctype html>") == 1
