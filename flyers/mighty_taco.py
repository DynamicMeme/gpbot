"""Mighty Taco — scans the homepage for promotional images."""
from __future__ import annotations

from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from .base import FlyerResult, FlyerScraper

URL = "https://www.mightytaco.com/"

# Only these deals should be posted — everything else is filtered out.
# Mighty Taco has renamed the Saturday deal before (e.g. "Saturday Special" ->
# "Super Saturday"), so both names are allowed in case it gets renamed again.
ALLOWED_DEALS = {"Mighty Monday", "Saturday Special", "Super Saturday"}


# Filename abbreviations used since the site redesign, e.g. "mm-quesadilla.jpg".
FILENAME_PREFIXES = {"mm": "Mighty Monday", "ss": "Saturday Special"}


def _deal_label(url: str, alt: str = "") -> str | None:
    """Return the allowed deal an image advertises, or None if it isn't one.

    The alt text ("Mighty Monday: In-store or on our app...") is the primary
    signal. Only the part before the colon counts, since other promos can
    mention these days in passing ("Monday to Saturday 4pm to 8pm").
    Filenames are the fallback, in either the current style ("mm-quesadilla.jpg")
    or the older one ("mighty-monday_nachos-deluxe.jpg").
    """
    alt_label = alt.split(":", 1)[0].strip().title()
    if alt_label in ALLOWED_DEALS:
        return alt_label

    name = url.split("?", 1)[0].rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()
    file_label = name.split("_")[0].replace("-", " ").title()
    if file_label in ALLOWED_DEALS:
        return file_label
    return FILENAME_PREFIXES.get(name.split("-")[0])


class MightyTacoScraper(FlyerScraper):
    store_name = "Mighty Taco"
    store_key = "mighty_taco"

    async def fetch(self) -> FlyerResult | None:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as http:
            resp = await http.get(URL)
            resp.raise_for_status()

        soup = BeautifulSoup(resp.text, "html.parser")
        images: list[str] = []
        labels: list[str] = []

        for img in soup.find_all("img"):
            src = img.get("src", "")
            if "/promos/" not in src:
                continue
            # Skip mobile variants — the desktop image covers it.
            if "-mobile" in src.lower():
                continue
            full = urljoin(URL, src)
            label = _deal_label(full, img.get("alt") or "")
            # Only keep the two deals we care about.
            if label is None:
                continue
            if full not in images:
                images.append(full)
                labels.append(label)

        if not images:
            return None

        date_range = ", ".join(labels)

        return FlyerResult(
            store_name=self.store_name,
            store_key=self.store_key,
            source_url=URL,
            image_urls=images,
            date_range=date_range,
        )
