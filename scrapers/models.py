from pydantic import BaseModel, Field
from typing import Optional, List
from enum import Enum
from datetime import datetime, timezone


class Platform(str, Enum):
    NOON = "Noon Groceries"
    LULU = "Lulu Hypermarket"
    CARREFOUR = "Carrefour UAE"
    EL_GROCER = "El Grocer"
    TALABAT = "Talabat Market"
    CHOITHRAMS = "Choithrams"
    SPINNEYS = "Spinneys"
    KIBSONS = "Kibsons"
    AMAZON_FRESH = "Amazon Fresh"
    GRANDIOSE = "Grandiose"
    UNION_COOP = "Union Coop"
    DELIVEROO = "Deliveroo HOP"
    SMILES = "Smiles Grocery"
    UNKNOWN = "Unknown"


class OfferType(str, Enum):
    DISCOUNT = "discount"
    PRICE_DROP = "price_drop"
    BUNDLE = "bundle"
    PROMO_CODE = "promo_code"
    SALE = "sale"
    NONE = "none"


class OfferInfo(BaseModel):
    offer_type: OfferType = OfferType.NONE
    original_price: Optional[float] = None
    discount_percent: Optional[float] = None
    discount_amount: Optional[float] = None
    promo_code: Optional[str] = None
    promo_description: Optional[str] = None
    badge_text: Optional[str] = None  # e.g., "50% OFF", "MEGA DEAL"
    savings: Optional[float] = None


class GroceryProduct(BaseModel):
    platform: str
    title: str
    price_aed: float
    original_price_aed: Optional[float] = None
    unit: Optional[str] = "Item"
    quantity: Optional[str] = None
    weight: Optional[str] = None
    product_id: Optional[str] = None
    url: Optional[str] = None
    image_url: Optional[str] = None
    offer: OfferInfo = Field(default_factory=OfferInfo)
    in_stock: bool = True
    rating: Optional[float] = None
    search_query: str = ""
    relevance_score: float = Field(
        default=0.0,
        description="0-1 score: how closely the title matches the search query",
    )
    scraped_at: Optional[datetime] = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC timestamp when this product was scraped live",
    )

    @property
    def effective_price(self) -> float:
        return self.price_aed

    @property
    def has_offer(self) -> bool:
        return self.offer.offer_type != OfferType.NONE


class SearchResult(BaseModel):
    query: str
    products: List[GroceryProduct]
    total_results: int = 0
    platforms_searched: int = 0
    platforms_succeeded: int = 0
    errors: List[str] = []
    # True when this answer came from the short-lived search cache instead of a
    # fresh scrape. The UI shows the age so an older price is never passed off
    # as live.
    cached: bool = False
    cache_age_seconds: float = 0.0


class BestValueItem(BaseModel):
    query: str
    best_price: GroceryProduct
    all_options: List[GroceryProduct]
    total_savings: float = 0.0
    average_price: float = 0.0
    price_range: str = ""
