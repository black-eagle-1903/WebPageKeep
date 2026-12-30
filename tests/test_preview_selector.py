from __future__ import annotations

import pytest
from playwright.async_api import async_playwright

from webpagekeep.services.preview_selector import PREVIEW_SELECTOR_SCRIPT


@pytest.mark.asyncio
async def test_selection_panel_scrolls_long_frame_list_without_hiding_footer() -> None:
    """Long lists must scroll inside the panel while its actions stay visible."""

    frame_markup = "".join(
        f'<iframe title="Frame {index}"></iframe>'
        for index in range(40)
    )

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        try:
            page = await browser.new_page(viewport={"width": 1024, "height": 540})
            await page.set_content(f"<!doctype html><html><body>{frame_markup}</body></html>")
            await page.evaluate(PREVIEW_SELECTOR_SCRIPT)

            metrics = await page.evaluate(
                """() => {
                    const host = document.querySelector('#__webpagekeep_preview_host__');
                    const shadow = host && host.shadowRoot;
                    const panel = shadow && shadow.querySelector('.panel');
                    const body = shadow && shadow.querySelector('.body');
                    const footer = shadow && shadow.querySelector('footer');
                    if (!panel || !body || !footer) {
                        throw new Error('Preview panel structure was not created.');
                    }
                    return {
                        bodyClientHeight: body.clientHeight,
                        bodyScrollHeight: body.scrollHeight,
                        bodyOverflowY: getComputedStyle(body).overflowY,
                        footerBottom: footer.getBoundingClientRect().bottom,
                        panelBottom: panel.getBoundingClientRect().bottom,
                        viewportHeight: window.innerHeight,
                    };
                }"""
            )
        finally:
            await browser.close()

    assert metrics["bodyOverflowY"] == "auto"
    assert metrics["bodyClientHeight"] > 0
    assert metrics["bodyScrollHeight"] > metrics["bodyClientHeight"]
    assert metrics["footerBottom"] <= metrics["panelBottom"] + 1
    assert metrics["panelBottom"] <= metrics["viewportHeight"] - 11
