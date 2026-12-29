from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path

from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from playwright.async_api import async_playwright

from webpagekeep.domain.models import CaptureOptions, CaptureResult
from webpagekeep.domain.url_utils import normalize_url
from webpagekeep.services.asset_embedder import AssetEmbedder

ProgressCallback = Callable[[str], None]


async def capture_page(
    options: CaptureOptions,
    progress: ProgressCallback | None = None,
) -> CaptureResult:
    """Render a URL in headless Chromium and save a self-contained HTML file."""

    def report(message: str) -> None:
        if progress is not None:
            progress(message)

    url = normalize_url(options.url)
    output_path = options.output_path.expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    report("Chromium başlatılıyor…")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            context = await browser.new_context(
                viewport={
                    "width": options.viewport_width,
                    "height": options.viewport_height,
                },
                device_scale_factor=1,
                ignore_https_errors=True,
            )
            page = await context.new_page()
            page.set_default_timeout(options.timeout_ms)

            report(f"Sayfa açılıyor: {url}")
            await page.goto(url, wait_until="domcontentloaded", timeout=options.timeout_ms)

            report("Sayfanın ağ işlemleri tamamlanması bekleniyor…")
            try:
                await page.wait_for_load_state("networkidle", timeout=min(options.timeout_ms, 15_000))
            except PlaywrightTimeoutError:
                report("Ağ tamamen sakinleşmedi; mevcut sayfa durumu üzerinden devam ediliyor…")

            report("Yazı tipleri ve tembel yüklenen görseller hazırlanıyor…")
            try:
                await page.evaluate(
                    "() => document.fonts ? document.fonts.ready.then(() => true) : Promise.resolve(true)"
                )
                await page.evaluate(
                    """async () => {
                        const images = Array.from(document.images);
                        for (const image of images) image.loading = 'eager';

                        const pageHeight = Math.max(
                            document.body ? document.body.scrollHeight : 0,
                            document.documentElement.scrollHeight
                        );
                        const step = Math.max(window.innerHeight, 600);
                        for (let y = 0; y < pageHeight; y += step) {
                            window.scrollTo(0, y);
                            await new Promise(resolve => setTimeout(resolve, 100));
                        }
                        window.scrollTo(0, 0);
                        await Promise.all(images.map(image => image.decode().catch(() => undefined)));
                    }"""
                )
            except Exception as exc:
                report(f"Bazı görseller/yazı tipleri beklenemedi: {exc}")

            final_url = page.url
            page_title = await page.title()
            html = await page.content()

            report("CSS, font, görsel ve diğer kaynaklar HTML içine gömülüyor…")
            embedder = AssetEmbedder(context.request)
            self_contained_html = await embedder.embed_document(
                html,
                final_url,
                keep_scripts=options.keep_scripts,
            )

            report("HTML dosyası yazılıyor…")
            temporary_path = output_path.with_suffix(output_path.suffix + ".tmp")
            temporary_path.write_text(self_contained_html, encoding="utf-8")
            temporary_path.replace(output_path)

            report("Yakalama tamamlandı.")
            return CaptureResult(
                output_path=output_path,
                page_title=page_title,
                final_url=final_url,
                embedded_assets=embedder.embedded_count,
                warnings=tuple(embedder.warnings),
            )
        finally:
            await browser.close()
