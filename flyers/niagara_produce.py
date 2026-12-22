"""Niagara Produce — flyer PNGs whose filenames include the date range."""
from __future__ import annotations

import re
from urllib.parse import unquote, urljoin

import httpx
from bs4 import BeautifulSoup

from .base import FlyerResult, FlyerScraper

URL = "https://www.niagaraproduce.com/weekly-specials"

# Filenames look like "April 24 - April 30 Print-1.png" (URL-encoded with %20).
DATE_RANGE_RE = re.compile(
    r"([A-Z][a-z]+ \d{1,2}\s*-\s*[A-Z][a-z]+ \d{1,2})",
)


class NiagaraProduceScraper(FlyerScraper):
    store_name = "Niagara Produce"
    store_key = "niagara_produce"

    async def fetch(self) -> FlyerResult | None:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as http:
            resp = await http.get(URL)
            resp.raise_for_status()

        soup = BeautifulSoup(resp.text, "html.parser")
        images: list[str] = []
        date_range: str | None = None

        for img in soup.find_all("img"):
            src = img.get("src", "")
            decoded = unquote(src)
            # Flyer images are PNGs whose names include "Print" and a date range.
            if "Print" in decoded and decoded.lower().endswith(".png"):
                full = urljoin(URL, src)
                if full not in images:
                    images.append(full)
                if date_range is None:
                    m = DATE_RANGE_RE.search(decoded)
                    if m:
                        date_range = m.group(1)

        if not images:
            return None

        return FlyerResult(
            store_name=self.store_name,
            store_key=self.store_key,
            source_url=URL,
            image_urls=images,
            date_range=date_range,
        )
