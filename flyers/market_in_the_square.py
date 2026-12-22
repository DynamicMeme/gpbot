"""The Market in the Square — flyer is rendered client-side, so we use Playwright.

Strategy: load the weekly-ads page in a headless browser, wait for images to load,
then scrape <img> srcs that look like flyer pages. We also intercept network requests
to catch any flyer images loaded via XHR/fetch (e.g. inside iframes).
"""
from __future__ import annotations

import asyncio
import logging
import re
from urllib.parse import urlparse

from playwright.async_api import async_playwright

from .base import FlyerResult, FlyerScraper

URL = "https://www.themarketinthesquare.com/weekly-ads"

# Flyer images on ShopHero-style platforms tend to live on CDN paths containing
# "weekly", "circular", "flyer", or "ad", and are large JPG/PNG/WebP files.
FLYER_PATH_HINTS = re.compile(
    r"(weekly|circular|flyer|ad[-_]?image|page[-_]?\d+)",
    re.IGNORECASE,
)
IMAGE_EXT_RE = re.compile(r"\.(jpe?g|png|webp)(\?|$)", re.IGNORECASE)

# Skip obvious non-flyer assets.
SKIP_PATH_HINTS = re.compile(
    r"(logo|icon|favicon|sprite|avatar|banner[-_]?ad)",
    re.IGNORECASE,
)

log = logging.getLogger(__name__)


class MarketInTheSquareScraper(FlyerScraper):
    store_name = "The Market in the Square"
    store_key = "market_in_the_square"

    async def fetch(self) -> FlyerResult | None:
        captured: list[str] = []

        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            context = await browser.new_context(
                viewport={"width": 1400, "height": 2000},
                user_agent=(
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
                ),
            )
            page = await context.new_page()

            # Capture every image-looking response — flyer images often load
            # from iframes or XHRs we can't see in the DOM.
            def on_response(response) -> None:
                url = response.url
                if not IMAGE_EXT_RE.search(url):
                    return
                if SKIP_PATH_HINTS.search(url):
                    return
                if FLYER_PATH_HINTS.search(url):
                    if url not in captured:
                        captured.append(url)

            page.on("response", on_response)

            try:
                await page.goto(URL, wait_until="networkidle", timeout=45_000)
            except Exception as e:
                log.warning("networkidle wait timed out, continuing: %s", e)

            # Give late-loading flyer viewers a moment to populate.
            await asyncio.sleep(4)

            # Also pull <img> srcs from the rendered DOM (including iframes).
            try:
                dom_images = await page.evaluate(
                    """
                    () => {
                        const urls = new Set();
                        const collect = (root) => {
                            root.querySelectorAll('img').forEach(i => {
                                if (i.src) urls.add(i.src);
                                if (i.dataset && i.dataset.src) urls.add(i.dataset.src);
                            });
                        };
                        collect(document);
                        document.querySelectorAll('iframe').forEach(f => {
                            try { if (f.contentDocument) collect(f.contentDocument); }
                            catch (e) { /* cross-origin */ }
                        });
                        return Array.from(urls);
                    }
                    """
                )
                for url in dom_images:
                    if (
                        IMAGE_EXT_RE.search(url)
                        and not SKIP_PATH_HINTS.search(url)
                        and FLYER_PATH_HINTS.search(url)
                        and url not in captured
                    ):
                        captured.append(url)
            except Exception:
                log.exception("DOM image scan failed")

            await browser.close()

        if not captured:
            log.warning(
                "No flyer images detected for Market in the Square — the page "
                "structure may have changed. Inspect manually and update "
                "FLYER_PATH_HINTS in scrapers/market_in_the_square.py."
            )
            return None

        # Stable order: by URL so the same flyer always hashes the same.
        captured.sort()

        return FlyerResult(
            store_name=self.store_name,
            store_key=self.store_key,
            source_url=URL,
            image_urls=captured,
        )
