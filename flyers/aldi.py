"""ALDI — the weekly flyer is a few static JPGs hosted on Instacart's CDN
(ALDI's online storefront runs on Instacart's platform), but which flyer you
get is driven by IP geolocation rather than an explicit store id. Navigating
straight to the print flyer URL in a fresh browser session also just
redirects back to the homepage — it needs a session/location context set
first — so we load the homepage, then navigate to the print page within that
same session, same as the Tops scraper.

NOTE: this only returns the correct (Buffalo-area) flyer when run from an IP
that geolocates near here — e.g. a home connection. Running it from a VPS in
another region would silently pick up that region's flyer instead.
"""
from __future__ import annotations

import asyncio
import logging
import re

from playwright.async_api import async_playwright

from .base import FlyerResult, FlyerScraper

HOME_URL = "https://www.aldi.us/"
PRINT_URL = "https://www.aldi.us/store/aldi/flyers/view/weekly/print"

IMAGE_RE = re.compile(
    r"instacart\.com/assets/domains/flyer_pages/aldi/.*\.(?:jpe?g|png)(?:\?.*)?$",
    re.IGNORECASE,
)

log = logging.getLogger(__name__)


class AldiScraper(FlyerScraper):
    store_name = "ALDI"
    store_key = "aldi"

    async def fetch(self) -> FlyerResult | None:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            page = await browser.new_page(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
                )
            )

            # ALDI's storefront polls continuously in the background, so
            # "networkidle" never fires — use "load" plus a fixed buffer.
            try:
                await page.goto(HOME_URL, wait_until="load", timeout=45_000)
            except Exception as e:
                log.warning("Timed out loading ALDI homepage, continuing: %s", e)
            await asyncio.sleep(5)

            try:
                await page.goto(PRINT_URL, wait_until="load", timeout=45_000)
            except Exception as e:
                log.warning("Timed out loading ALDI print flyer, continuing: %s", e)
            await asyncio.sleep(3)

            srcs = await page.evaluate(
                "() => Array.from(document.querySelectorAll('img')).map(i => i.src)"
            )

            date_range = None
            try:
                date_range = await page.evaluate(
                    """
                    () => {
                        const el = Array.from(document.querySelectorAll('*'))
                            .find(e => e.children.length === 0 && /^Valid\\s/.test(e.textContent || ''));
                        return el ? el.textContent.replace(/^Valid\\s+/, '').trim() : null;
                    }
                    """
                )
            except Exception:
                log.exception("Failed to read ALDI ad date range")

            await browser.close()

        images = [src for src in srcs if IMAGE_RE.search(src)]

        if not images:
            log.warning(
                "No flyer page images found for ALDI — the flyer page structure "
                "may have changed. Inspect %s manually and update IMAGE_RE in "
                "scrapers/aldi.py.",
                PRINT_URL,
            )
            return None

        return FlyerResult(
            store_name=self.store_name,
            store_key=self.store_key,
            source_url=PRINT_URL,
            image_urls=images,
            date_range=date_range,
        )
