"""Per-store flyer scrapers (ported from FlyerBot). Add a store by subclassing FlyerScraper and registering it here."""
from .base import FlyerResult, FlyerScraper
from .niagara_produce import NiagaraProduceScraper
from .sloan import SloanScraper
from .market_in_the_square import MarketInTheSquareScraper
from .mighty_taco import MightyTacoScraper
from .tops import TopsScraper
from .dashs_market import DashsMarketScraper
from .aldi import AldiScraper

SCRAPERS: list[type[FlyerScraper]] = [
    SloanScraper,
    NiagaraProduceScraper,
    MarketInTheSquareScraper,
    MightyTacoScraper,
    TopsScraper,
    DashsMarketScraper,
    AldiScraper,
]

__all__ = ["FlyerResult", "FlyerScraper", "SCRAPERS"]
