"""Base classes for all flyer scrapers."""
from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class FlyerResult:
    store_name: str
    store_key: str           # stable identifier used as a state key
    source_url: str          # page the flyer lives on
    image_urls: list[str]    # full-resolution flyer images, in order
    date_range: str | None = None  # e.g. "April 24 - April 30" if discoverable
    content_hash: str = field(init=False)

    def __post_init__(self) -> None:
        # Hash the image URLs — when stores rotate flyers the URLs change,
        # so this is a reliable change signal without downloading the images.
        joined = "|".join(self.image_urls)
        self.content_hash = hashlib.sha256(joined.encode()).hexdigest()


class FlyerScraper(ABC):
    store_name: str = ""
    store_key: str = ""

    @abstractmethod
    async def fetch(self) -> FlyerResult | None:
        """Return a FlyerResult, or None if no flyer could be found."""
