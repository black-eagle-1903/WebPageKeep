import base64
import re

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
        self.calls: list[str] = []

    async def get(self, url: str, **_kwargs):
        self.calls.append(url)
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


@pytest.mark.asyncio
async def test_keep_scripts_supports_wp_rocket_deferred_script_attributes():
    script_url = "https://example.test/wp-content/cache/header.js"
    request = FakeRequest({script_url: (b"window.rocketAsset = true;", "text/javascript")})
    embedder = AssetEmbedder(request)

    result = await embedder.embed_document(
        '<html><head><script type="text/rocketlazyloadscript" '
        'data-rocket-type="text/javascript" data-rocket-src="/wp-content/cache/header.js" '
        'data-rocket-defer defer></script></head><body></body></html>',
        "https://example.test/article",
        keep_scripts=True,
    )

    assert "window.rocketAsset = true;" in result
    assert "data-rocket-src" not in result
    assert "data-rocket-type" not in result
    assert "text/rocketlazyloadscript" not in result
    assert "data-rocket-defer" not in result
    assert embedder.embedded_count == 1


@pytest.mark.asyncio
async def test_keep_scripts_does_not_inline_module_scripts_with_relative_imports():
    module_url = "https://example.test/assets/app.mjs"
    request = FakeRequest({module_url: (b'import "./chunk.js";', "text/javascript")})
    embedder = AssetEmbedder(request)

    result = await embedder.embed_document(
        '<html><head><script type="module" src="/assets/app.mjs"></script></head></html>',
        "https://example.test/article",
        keep_scripts=True,
    )

    assert 'type="module"' in result
    assert 'src="https://example.test/assets/app.mjs"' in result
    assert "import \"./chunk.js\";" not in result
    assert any("Modül/import-map" in warning for warning in embedder.warnings)


@pytest.mark.asyncio
async def test_preloaded_browser_response_is_reused_for_dynamic_inline_style():
    font_url = "https://example.test/fonts/reading.woff2?v=2"
    font_bytes = b"captured-font-bytes"

    class NoNetworkRequest:
        async def get(self, url: str, **_kwargs):
            raise AssertionError(f"Unexpected second request: {url}")

    embedder = AssetEmbedder(
        NoNetworkRequest(),
        preloaded_resources={font_url: (font_bytes, "font/woff2")},
    )
    result = await embedder.embed_document(
        '<html><head><style>@font-face{font-family:Reading;'
        'src:url("https://example.test/fonts/reading.woff2?v=2") format("woff2")}'
        '</style></head><body></body></html>',
        "https://example.test/article",
        keep_scripts=False,
    )

    encoded = base64.b64encode(font_bytes).decode("ascii")
    assert f"data:font/woff2;base64,{encoded}" in result
    assert embedder.embedded_count == 1


@pytest.mark.asyncio
async def test_css_tokenizer_rewrites_imported_fonts_and_quoted_urls_with_fragments():
    stylesheet_url = "https://example.test/css/site.css"
    imported_url = "https://example.test/css/extra.css"
    image_url = "https://example.test/css/images/hero(2).webp"
    font_url = "https://example.test/fonts/reading.woff2"
    request = FakeRequest(
        {
            stylesheet_url: (
                b'@import url("extra.css") screen; '
                b'.hero{background-image:url("images/hero(2).webp");mask:url("#mask")}',
                "text/css",
            ),
            imported_url: (
                b'@font-face{font-family:Reading;src:url("../fonts/reading.woff2") format("woff2")}',
                "text/css",
            ),
            image_url: (b"hero-image", "image/webp"),
            font_url: (b"font-bytes", "font/woff2"),
        }
    )
    embedder = AssetEmbedder(request)

    result = await embedder.embed_document(
        '<html><head><link rel="stylesheet" href="/css/site.css"></head><body></body></html>',
        "https://example.test/article",
        keep_scripts=False,
    )

    image_data = base64.b64encode(b"hero-image").decode("ascii")
    font_data = base64.b64encode(b"font-bytes").decode("ascii")
    assert f"data:image/webp;base64,{image_data}" in result
    assert '@import url("data:text/css;base64,' in result
    assert 'url("#mask")' in result
    assert "https://example.test/css/images/hero(2).webp" in request.calls
    assert "https://example.test/fonts/reading.woff2" in request.calls
    assert all("#mask" not in url for url in request.calls)
    assert f"data:font/woff2;base64,{font_data}" not in result  # nested CSS is a data import

    match = re.search(r'@import url\("data:text/css;base64,([^"]+)"\)', result)
    assert match is not None
    imported_css = base64.b64decode(match.group(1)).decode("utf-8")
    assert f"data:font/woff2;base64,{font_data}" in imported_css


@pytest.mark.asyncio
async def test_lazy_image_attributes_are_embedded_when_browser_left_placeholder_src():
    image_url = "https://example.test/images/article.webp"
    image_bytes = b"real-image-bytes"
    request = FakeRequest({image_url: (image_bytes, "image/webp")})
    embedder = AssetEmbedder(request)

    result = await embedder.embed_document(
        '<html><body><img src="data:image/gif;base64,placeholder" '
        'data-lazy-src="/images/article.webp" data-lazy-srcset="/images/article.webp 1x"></body></html>',
        "https://example.test/article",
        keep_scripts=False,
    )

    encoded = base64.b64encode(image_bytes).decode("ascii")
    assert f'src="data:image/webp;base64,{encoded}"' in result
    assert "data-lazy-src" not in result
    assert "data-lazy-srcset" not in result


@pytest.mark.asyncio
async def test_on_demand_fetch_budget_is_enforced_and_reported_once():
    request = FakeRequest(
        {
            "https://example.test/a.png": (b"a", "image/png"),
            "https://example.test/b.png": (b"b", "image/png"),
            "https://example.test/c.png": (b"c", "image/png"),
        }
    )
    embedder = AssetEmbedder(request, max_fetches=1)

    result = await embedder.embed_document(
        '<html><body><img src="/a.png"><img src="/b.png"><img src="/c.png"></body></html>',
        "https://example.test/article",
        keep_scripts=False,
    )

    assert "data:image/png;base64,YQ==" in result
    assert "https://example.test/b.png" in result
    assert "https://example.test/c.png" in result
    assert len(request.calls) == 1
    assert len([warning for warning in embedder.warnings if "isteği sınırına" in warning]) == 1


@pytest.mark.asyncio
async def test_script_preloads_are_removed_when_scripts_are_disabled():
    embedder = AssetEmbedder(FakeRequest({}))
    result = await embedder.embed_document(
        '<html><head>'
        '<link rel="preload" as="script" href="/app.js">'
        '<link rel="modulepreload" href="/module.js">'
        '<link rel="preload" as="fetch" href="/catalog.json">'
        '</head><body>Article</body></html>',
        "https://example.test/",
        keep_scripts=False,
    )

    assert 'href="/app.js"' not in result
    assert 'href="/module.js"' not in result
    assert 'href="/catalog.json"' not in result


@pytest.mark.asyncio
async def test_modulepreload_stays_absolute_when_scripts_are_retained():
    embedder = AssetEmbedder(FakeRequest({}))
    result = await embedder.embed_document(
        '<html><head><link rel="modulepreload" href="/assets/app.js"></head></html>',
        "https://example.test/article",
        keep_scripts=True,
    )

    assert 'href="https://example.test/assets/app.js"' in result
    assert 'data:text/javascript;base64,' not in result


@pytest.mark.asyncio
async def test_css_font_and_image_use_extension_when_server_reports_text_plain():
    font_url = "https://example.test/fonts/reading.woff2"
    image_url = "https://example.test/images/quote.svg"
    request = FakeRequest(
        {
            font_url: (b"font-bytes", "text/plain"),
            image_url: (b"<svg></svg>", "text/plain"),
        }
    )
    embedder = AssetEmbedder(request)

    result = await embedder.embed_document(
        '<html><head><style>'
        '@font-face{font-family:Reading;src:url("/fonts/reading.woff2") format("woff2")}'
        '.quote{background-image:url("/images/quote.svg")}'
        '</style></head><body></body></html>',
        "https://example.test/article",
        keep_scripts=False,
    )

    font_data = base64.b64encode(b"font-bytes").decode("ascii")
    image_data = base64.b64encode(b"<svg></svg>").decode("ascii")
    assert f"data:font/woff2;base64,{font_data}" in result
    assert f"data:image/svg+xml;base64,{image_data}" in result
    assert not any("CSS kaynağı çevrimdışı" in warning for warning in embedder.warnings)


@pytest.mark.asyncio
async def test_unavailable_relative_css_resource_is_made_absolute_and_warned():
    missing_url = "https://example.test/images/missing.webp"
    request = FakeRequest({})
    embedder = AssetEmbedder(request)

    result = await embedder.embed_document(
        '<html><head><style>.hero{background-image:url("/images/missing.webp")}</style>'
        '</head><body></body></html>',
        "https://example.test/article",
        keep_scripts=False,
    )

    assert f'url("{missing_url}")' in result
    assert any(
        "CSS kaynağı çevrimdışı HTML içine gömülemedi" in warning and missing_url in warning
        for warning in embedder.warnings
    )
    assert request.calls == [missing_url]


@pytest.mark.asyncio
async def test_css_fallback_warning_is_deduplicated_for_repeated_url():
    missing_url = "https://example.test/images/missing.png"
    embedder = AssetEmbedder(FakeRequest({}))

    result = await embedder.embed_document(
        '<html><head><style>'
        '.one{background:url("/images/missing.png")}'
        '.two{mask-image:url("/images/missing.png")}'
        '</style></head><body></body></html>',
        "https://example.test/article",
        keep_scripts=False,
    )

    assert result.count(missing_url) == 2
    warnings = [item for item in embedder.warnings if "CSS kaynağı çevrimdışı" in item]
    assert len(warnings) == 1
