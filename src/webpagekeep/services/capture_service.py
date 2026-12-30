from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path

from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from playwright.async_api import async_playwright

from webpagekeep.domain.models import CaptureOptions, CaptureResult
from webpagekeep.domain.url_utils import normalize_url
from webpagekeep.services.asset_embedder import AssetEmbedder
from webpagekeep.services.content_selection import apply_content_selection
from webpagekeep.services.preview_selector import choose_content_selection
from webpagekeep.services.response_collector import BrowserResponseCollector

ProgressCallback = Callable[[str], None]


async def capture_page(
    options: CaptureOptions,
    progress: ProgressCallback | None = None,
) -> CaptureResult:
    """Render, preview/select page content, and save a self-contained HTML file."""

    def report(message: str) -> None:
        if progress is not None:
            progress(message)

    url = normalize_url(options.url)
    output_path = options.output_path.expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    report("Chromium başlatılıyor…")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=not options.show_preview)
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
            response_collector = BrowserResponseCollector(keep_scripts=options.keep_scripts)
            response_collector.attach(page)

            report(f"Sayfa açılıyor: {url}")
            await page.goto(url, wait_until="domcontentloaded", timeout=options.timeout_ms)

            report("Sayfanın ağ işlemleri tamamlanması bekleniyor…")
            try:
                await page.wait_for_load_state("networkidle", timeout=min(options.timeout_ms, 15_000))
            except PlaywrightTimeoutError:
                report("Ağ tamamen sakinleşmedi; mevcut sayfa durumu üzerinden devam ediliyor…")

            # Show the interactive picker after the first render. The user can
            # scroll the original page and select DOM regions in this same browser
            # page; no second rendering engine or second navigation is involved.
            if options.show_preview:
                selection = await choose_content_selection(page, progress=report)
            else:
                selection = None

            report("Yazı tipleri ve tembel yüklenen görseller hazırlanıyor…")
            try:
                scroll_result = await page.evaluate(
                    """async () => {
                        const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
                        const step = Math.max(window.innerHeight, 600);
                        const maxSteps = 300;
                        let y = 0;
                        let steps = 0;
                        let maxScroll = 0;

                        // Re-read scrollHeight as lazy loaders may append content while
                        // the page is being visited. The step cap prevents infinite feeds
                        // from turning a single-page capture into an unbounded crawl.
                        while (steps < maxSteps) {
                            const pageHeight = Math.max(
                                document.body ? document.body.scrollHeight : 0,
                                document.documentElement.scrollHeight
                            );
                            maxScroll = Math.max(0, pageHeight - window.innerHeight);
                            if (y > maxScroll) break;
                            window.scrollTo(0, y);
                            await sleep(100);
                            y += step;
                            steps += 1;
                        }

                        const finalHeight = Math.max(
                            document.body ? document.body.scrollHeight : 0,
                            document.documentElement.scrollHeight
                        );
                        maxScroll = Math.max(0, finalHeight - window.innerHeight);
                        const scrollCapped = steps >= maxSteps && y <= maxScroll;
                        window.scrollTo(0, maxScroll);
                        await sleep(150);
                        window.scrollTo(0, 0);

                        // Re-query after scrolling because lazy loaders may have inserted
                        // additional image elements after the initial DOM snapshot.
                        const images = Array.from(document.images);
                        for (const image of images) image.loading = 'eager';
                        await Promise.all(images.map(image => image.decode().catch(() => undefined)));
                        if (document.fonts && document.fonts.ready) {
                            await document.fonts.ready.catch(() => undefined);
                        }
                        return { scrollCapped };
                    }"""
                )
                if isinstance(scroll_result, dict) and scroll_result.get("scrollCapped"):
                    response_collector.warnings.append(
                        "Sayfa çok uzun veya sürekli içerik ekliyor; tembel yükleme taraması güvenli adım sınırında durduruldu."
                    )
            except Exception as exc:
                report(f"Bazı görseller/yazı tipleri beklenemedi: {exc}")

            # Lazy-loaded stylesheets, fonts and images may arrive only after the
            # scrolling pass. Give those requests a bounded settling window.
            try:
                await page.wait_for_load_state(
                    "networkidle", timeout=min(options.timeout_ms, 8_000)
                )
            except PlaywrightTimeoutError:
                pass
            await response_collector.drain()

            final_url = page.url
            page_title = await page.title()
            html = await page.content()
            selection_warnings: tuple[str, ...] = ()
            if selection is not None:
                report("Seçilen içerik HTML belgesine uygulanıyor…")
                html, selection_warnings = apply_content_selection(html, selection)

            report("CSS, font, görsel ve diğer kaynaklar HTML içine gömülüyor…")
            embedder = AssetEmbedder(
                context.request,
                preloaded_resources=response_collector.resources,
            )
            embedder.warnings.extend(response_collector.warnings)
            embedder.warnings.extend(selection_warnings)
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
