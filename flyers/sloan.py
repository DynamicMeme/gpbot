"""Sloan Super Market — flyer is two static JPGs on the weekly-circular page."""
from __future__ import annotations

from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from .base import FlyerResult, FlyerScraper

URL = "https://www.sloansupermarket.com/weekly-circular.html"


class SloanScraper(FlyerScraper):
    store_name = "Sloan Super Market"
    store_key = "sloan"

    async def fetch(self) -> FlyerResult | None:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as http:
            resp = await http.get(URL)
            resp.raise_for_status()

        soup = BeautifulSoup(resp.text, "html.parser")
        # The flyer images live under /weekly-circular/ and are JPGs.
        images: list[str] = []
        for img in soup.find_all("img"):
            src = img.get("src", "")
            if "weekly-circular/" in src and src.lower().endswith((".jpg", ".jpeg")):
                full = urljoin(URL, src)
                if full not in images:
                    images.append(full)

        if not images:
            return None

        return FlyerResult(
            store_name=self.store_name,
            store_key=self.store_key,
            source_url=URL,
            image_urls=images,
        )
