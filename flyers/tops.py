"""Tops Friendly Markets — the store page sets a store-selection cookie and
lists several weekly ad "tabs" (main circular, inserts, coupons); the "Weekly
Specials" tab is the main flyer. Its URL embeds the current ad date so we
can't hardcode it, and navigating straight to it in a fresh browser context
returns an empty flip-book (the site needs the store cookie set first) — so
we load the store page, then click the tab within that same session.
"""
from __future__ import annotations

import asyncio
import logging
import re

from playwright.async_api import async_playwright

from .base import FlyerResult, FlyerScraper

STORE_URL = "https://www.topsmarkets.com/WeeklyAd/Store/108/"

# Full-page flyer scans live under this CDN path, named like
# "260830_BASE_1_Page_3_Zone_7.jpg" — capture the page number for ordering.
IMAGE_RE = re.compile(
    r"/G_WeeklyAd_TOPS/FIMG/.*_Page_(\d+)_.*\.(?:jpe?g|png)(?:\?.*)?$", re.IGNORECASE
)

log = logging.getLogger(__name__)


class TopsScraper(FlyerScraper):
    store_name = "Tops Markets"
    store_key = "tops"

    async def fetch(self) -> FlyerResult | None:
        pages: dict[int, str] = {}
        date_range = None
        ad_url = STORE_URL

        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            page = await browser.new_page(
                user_agent=(
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
                )
            )

            try:
                await page.goto(STORE_URL, wait_until="networkidle", timeout=45_000)
            except Exception as e:
                log.warning("networkidle wait timed out on store page, continuing: %s", e)

            tab = page.get_by_role("tab", name="Weekly Specials").first
            if await tab.count() == 0:
                log.warning("Could not find 'Weekly Specials' tab on Tops store page")
                await browser.close()
                return None

            # Clicking (rather than navigating directly to the tab's href in a
            # fresh context) keeps the store-selection cookie set above, which
            # the flyer viewer needs to return any page images.
            await tab.click()
            try:
                await page.wait_for_load_state("networkidle", timeout=45_000)
            except Exception as e:
                log.warning("networkidle wait timed out on ad page, continuing: %s", e)

            # Give the flip-book viewer a moment to populate page images.
            await asyncio.sleep(2)

            ad_url = page.url
            srcs = await page.evaluate(
                "() => Array.from(document.querySelectorAll('img')).map(i => i.src)"
            )

            try:
                date_range = await page.evaluate(
                    """
                    () => {
                        const cur = document.querySelector('.AdDatesCurrent');
                        const not_cur = document.querySelector('.AdDatesNotCur');
                        if (!cur || !not_cur) return null;
                        return cur.textContent.trim() + ' - ' + not_cur.textContent.trim();
                    }
                    """
                )
            except Exception:
                log.exception("Failed to read ad date range")

            await browser.close()

        for src in srcs:
            m = IMAGE_RE.search(src)
            if m:
                pages[int(m.group(1))] = src

        if not pages:
            log.warning(
                "No flyer page images found for Tops — the ad page structure "
                "may have changed. Inspect %s manually and update IMAGE_RE in "
                "scrapers/tops.py.",
                ad_url,
            )
            return None

        images = [pages[n] for n in sorted(pages)]

        return FlyerResult(
            store_name=self.store_name,
            store_key=self.store_key,
            source_url=ad_url,
            image_urls=images,
            date_range=date_range,
        )
