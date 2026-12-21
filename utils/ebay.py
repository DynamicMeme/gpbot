"""Minimal client for eBay's Browse API (read-only: searching and looking up listings).

Needs EBAY_CLIENT_ID and EBAY_CLIENT_SECRET (a Production keyset from developer.ebay.com).
"""
import asyncio
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import quote_plus, urljoin, urlparse

import aiohttp

API = "https://api.ebay.com"
MARKETPLACE = "EBAY_US"
CURRENCY = "USD"
TIMEOUT = aiohttp.ClientTimeout(total=15)

BUYING_OPTIONS = {"auction": "AUCTION", "bin": "FIXED_PRICE", "both": "AUCTION|FIXED_PRICE"}


class EbayError(Exception):
    """An eBay request failed. The message is safe to show to users."""


class RateLimited(EbayError):
    pass


class ItemNotFound(EbayError):
    pass


@dataclass
class Listing:
    id: str
    title: str
    price: float | None
    is_auction: bool
    bids: int = 0
    buy_now: float | None = None
    end: datetime | None = None
    created: datetime | None = None
    image: str | None = None
    condition: str | None = None
    shipping: float | None = None
    available: bool = True

    @property
    def url(self) -> str:
        return f"https://www.ebay.com/itm/{self.id}"

    def ended(self, now: datetime) -> bool:
        return not self.available or (self.end is not None and self.end <= now)


def configured() -> bool:
    return bool(os.getenv("EBAY_CLIENT_ID", "").strip() and os.getenv("EBAY_CLIENT_SECRET", "").strip())


def _money(value: dict | None) -> float | None:
    try:
        return float(value["value"])
    except (KeyError, TypeError, ValueError):
        return None


def _date(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def parse_listing(d: dict) -> Listing:
    """Handles both search results and single-item lookups."""
    options = d.get("buyingOptions") or []
    is_auction = "AUCTION" in options
    price = _money(d.get("price"))
    bid = _money(d.get("currentBidPrice"))
    parts = (d.get("itemId") or "").split("|")
    shipping = next((_money(o.get("shippingCost")) for o in d.get("shippingOptions") or []), None)
    stock = [a.get("estimatedAvailabilityStatus") for a in d.get("estimatedAvailabilities") or []]
    return Listing(
        id=str(d.get("legacyItemId") or (parts[1] if len(parts) > 1 else "")),
        title=d.get("title") or "(untitled)",
        price=bid if is_auction and bid is not None else price,
        is_auction=is_auction,
        bids=int(d.get("bidCount") or 0),
        buy_now=price if is_auction and "FIXED_PRICE" in options else None,
        end=_date(d.get("itemEndDate")),
        created=_date(d.get("itemCreationDate")),
        image=(d.get("image") or {}).get("imageUrl"),
        condition=d.get("condition"),
        shipping=shipping,
        available=not stock or any(s != "OUT_OF_STOCK" for s in stock),
    )


def build_filter(kind: str, min_price: float | None, max_price: float | None,
                 end_before: datetime | None = None) -> str:
    parts = [f"buyingOptions:{{{BUYING_OPTIONS[kind]}}}"]
    if min_price is not None or max_price is not None:
        low = f"{min_price:.2f}" if min_price is not None else ""
        high = f"{max_price:.2f}" if max_price is not None else ""
        parts.append(f"price:[{low}..{high}]" if high else f"price:[{low}]")
        parts.append(f"priceCurrency:{CURRENCY}")
    if end_before:
        parts.append(f"itemEndDate:[..{end_before.astimezone(timezone.utc):%Y-%m-%dT%H:%M:%SZ}]")
    return ",".join(parts)


def search_url(query: str, kind: str, min_price: float | None, max_price: float | None) -> str:
    """The same search on ebay.com, newest first."""
    url = f"https://www.ebay.com/sch/i.html?_nkw={quote_plus(query)}&_sop=10"
    if kind == "auction":
        url += "&LH_Auction=1"
    elif kind == "bin":
        url += "&LH_BIN=1"
    if min_price is not None:
        url += f"&_udlo={min_price:g}"
    if max_price is not None:
        url += f"&_udhi={max_price:g}"
    return url


# --- item links ---

_ITEM_PATH = re.compile(r"/itm/(?:[^/?#]+/)?(\d{9,15})(?:[/?#]|$)")


def _is_ebay_host(host: str | None) -> bool:
    host = (host or "").lower()
    return any(host == h or host.endswith("." + h) for h in ("ebay.com", "ebay.us"))


def item_id_from(text: str) -> str | None:
    """Item number from a full listing link or a bare item number."""
    text = text.strip().strip("<>")
    if re.fullmatch(r"\d{9,15}", text):
        return text
    parsed = urlparse(text if "://" in text else f"https://{text}")
    if not _is_ebay_host(parsed.hostname):
        return None
    m = _ITEM_PATH.search(parsed.path)
    return m.group(1) if m else None


async def resolve_item_id(text: str) -> str | None:
    """Like item_id_from, but also follows the short ebay.us links the eBay app shares.

    Only ever requests https URLs on eBay's own domains.
    """
    found = item_id_from(text)
    if found:
        return found
    url = text.strip().strip("<>")
    url = url if "://" in url else f"https://{url}"
    try:
        async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
            for _ in range(5):
                parsed = urlparse(url)
                if parsed.scheme != "https" or not _is_ebay_host(parsed.hostname) or parsed.port not in (None, 443):
                    return None
                async with session.get(url, allow_redirects=False) as resp:
                    location = resp.headers.get("Location")
                if not location:
                    return None
                url = urljoin(url, location)
                found = item_id_from(url)
                if found:
                    return found
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        return None
    return None


# --- API ---

class EbayClient:
    def __init__(self):
        self._token: str | None = None
        self._expires = 0.0
        self._lock = asyncio.Lock()

    async def _get_token(self, session: aiohttp.ClientSession) -> str:
        async with self._lock:
            if self._token and time.monotonic() < self._expires:
                return self._token
            auth = aiohttp.BasicAuth(os.getenv("EBAY_CLIENT_ID", "").strip(), os.getenv("EBAY_CLIENT_SECRET", "").strip())
            data = {"grant_type": "client_credentials", "scope": f"{API}/oauth/api_scope"}
            async with session.post(f"{API}/identity/v1/oauth2/token", data=data, auth=auth) as resp:
                if resp.status in (400, 401):
                    raise EbayError("eBay rejected the bot's API keys.")
                if resp.status != 200:
                    raise EbayError(f"eBay sign-in failed (status {resp.status}).")
                body = await resp.json()
            self._token = body["access_token"]
            self._expires = time.monotonic() + max(60, int(body.get("expires_in", 7200)) - 300)
            return self._token

    async def _get(self, path: str, params: dict) -> dict:
        try:
            async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
                for attempt in range(2):
                    headers = {"Authorization": f"Bearer {await self._get_token(session)}",
                               "X-EBAY-C-MARKETPLACE-ID": MARKETPLACE}
                    async with session.get(f"{API}/buy/browse/v1/{path}", params=params, headers=headers) as resp:
                        if resp.status == 200:
                            return await resp.json()
                        if resp.status == 401 and attempt == 0:
                            self._token = None
                            continue
                        if resp.status == 429:
                            raise RateLimited("The daily eBay lookup limit has been reached. Try again later.")
                        if resp.status == 404:
                            raise ItemNotFound("eBay doesn't have a listing with that number.")
                        try:
                            error = (await resp.json(content_type=None))["errors"][0]
                        except (ValueError, KeyError, IndexError, TypeError):
                            error = {}
                        if error.get("errorId") == 11006:
                            raise EbayError("That listing has several variations (size, color…), which can't be tracked.")
                        raise EbayError(f"eBay returned an error (status {resp.status}, code {error.get('errorId', '?')}).")
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise EbayError("Couldn't reach eBay.") from e
        raise EbayError("eBay rejected the bot's sign-in.")

    async def search(self, query: str, kind: str, min_price: float | None = None, max_price: float | None = None,
                     *, sort: str = "newlyListed", end_before: datetime | None = None,
                     limit: int = 50) -> tuple[int, list[Listing]]:
        """Returns (total matches, listings)."""
        data = await self._get("item_summary/search", {
            "q": query, "limit": str(limit), "sort": sort,
            "filter": build_filter(kind, min_price, max_price, end_before),
        })
        return int(data.get("total") or 0), [parse_listing(i) for i in data.get("itemSummaries") or []]

    async def item(self, item_id: str) -> Listing:
        return parse_listing(await self._get("item/get_item_by_legacy_id", {"legacy_item_id": item_id}))
