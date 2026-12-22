"""Dash's Market — flyer is a static page of full-size circular page JPGs.

Each store location has its own weekly circular, addressed by a
`circularstoreidentifier` query param. This uses the Clarence/Lancaster
location (closest to Alden, NY); swap CIRCULAR_STORE_ID for another store's
identifier (found on https://www.dashsmarket.com/locations/) to track a
different location instead.
"""
from __future__ import annotations

import re

import httpx
from bs4 import BeautifulSoup

from .base import FlyerResult, FlyerScraper

CIRCULAR_STORE_ID = "9II6K3KUV05K8BL4O2AWIQAXPXEMT11EJR7S0Q"  # Clarence / Lancaster
URL = f"https://www.dashsmarket.com/print-weekly-specials/?circularstoreidentifier={CIRCULAR_STORE_ID}"

DATE_RE = re.compile(r"Weekly Ad\s+(.+)")


class DashsMarketScraper(FlyerScraper):
    store_name = "Dash's Market"
    store_key = "dashs"

    async def fetch(self) -> FlyerResult | None:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
            )
        }
        async with httpx.AsyncClient(
            timeout=30.0, follow_redirects=True, headers=headers
        ) as http:
            resp = await http.get(URL)
            resp.raise_for_status()

        soup = BeautifulSoup(resp.text, "html.parser")

        images: list[str] = []
        for img in soup.select("div.page img"):
            src = img.get("src", "")
            if src and src not in images:
                images.append(src)

        if not images:
            return None

        date_range = None
        heading = soup.find("h1")
        if heading:
            m = DATE_RE.search(heading.get_text(strip=True))
            if m:
                date_range = m.group(1).strip()

        return FlyerResult(
            store_name=self.store_name,
            store_key=self.store_key,
            source_url=URL,
            image_urls=images,
            date_range=date_range,
        )
