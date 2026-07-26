from pydantic import BaseModel, Field, field_validator, computed_field
from decimal import Decimal
from datetime import datetime
from typing import Literal


class BTCCandle(BaseModel):
    timestamp: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    source: Literal["binance"] = "binance"
    interval: Literal["1m", "5m"] = "5m"

    @field_validator("high")
    @classmethod
    def high_gte_low(cls, v: Decimal, info) -> Decimal:
        if "low" in info.data and v < info.data["low"]:
            raise ValueError("high must be >= low")
        return v

    @property
    def is_bullish(self) -> bool:
        return self.close > self.open

    @property
    def body_pct(self) -> float:
        if self.open == 0:
            return 0.0
        return float(abs(self.close - self.open) / self.open * 100)


class OrderBook(BaseModel):
    timestamp: datetime
    bids: list[tuple[Decimal, Decimal]] = Field(description="(price, size) sorted desc")
    asks: list[tuple[Decimal, Decimal]] = Field(description="(price, size) sorted asc")
    source: Literal["binance"] = "binance"

    @property
    def mid_price(self) -> Decimal:
        if not self.bids or not self.asks:
            return Decimal("0")
        return (self.bids[0][0] + self.asks[0][0]) / 2

    @property
    def spread_pct(self) -> float:
        if not self.bids or not self.asks or self.mid_price == 0:
            return 0.0
        return float((self.asks[0][0] - self.bids[0][0]) / self.mid_price * 100)

    @property
    def imbalance(self) -> float:
        bid_vol = sum(s for _, s in self.bids[:5])
        ask_vol = sum(s for _, s in self.asks[:5])
        total = bid_vol + ask_vol
        if total == 0:
            return 0.0
        return float((bid_vol - ask_vol) / total)


class PolyMarket(BaseModel):
    market_id: str
    question: str
    yes_price: Decimal = Field(ge=Decimal("0"), le=Decimal("1"))
    no_price: Decimal = Field(ge=Decimal("0"), le=Decimal("1"))
    closes_at: datetime
    liquidity_usdc: Decimal = Field(ge=Decimal("0"))
    volume_24h: Decimal = Field(default=Decimal("0"))
    fetched_at: datetime = Field(default_factory=datetime.utcnow)
    # CLOB order placement needs the specific outcome TOKEN id (ERC1155),
    # not market_id (the question/condition id). None for mock markets.
    yes_token_id: str | None = None
    no_token_id: str | None = None
    # Per-market economics from Gamma — every market can differ, so these are
    # read from the API response, never assumed. Falls back to config defaults
    # only when Gamma omits the field.
    taker_fee_rate: float = Field(default=0.0, description="crypto_fees_v2 rate, e.g. 0.07")
    min_order_shares: float = Field(default=5.0, description="CLOB orderMinSize")
    tick_size: float = Field(default=0.01, description="orderPriceMinTickSize")
    best_bid: float | None = None
    best_ask: float | None = None
    neg_risk: bool = False
    # Slot boundaries: eventStartTime from Gamma — needed to query the official
    # price endpoint for the exact price-to-beat and resolution
    event_start_time: datetime | None = None

    @property
    def implied_up_prob(self) -> float:
        return float(self.yes_price)

    @computed_field  # serializable in model_dump()
    @property
    def seconds_remaining(self) -> float:
        now = datetime.now(tz=self.closes_at.tzinfo) if self.closes_at.tzinfo else datetime.utcnow()
        delta = (self.closes_at - now).total_seconds()
        return max(0.0, delta)

    @property
    def is_tradeable(self) -> bool:
        return (
            self.liquidity_usdc >= Decimal("50")
            and self.seconds_remaining > 20
            and self.seconds_remaining <= 310
        )
