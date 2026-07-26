from pydantic import BaseModel, Field, model_validator, computed_field
from decimal import Decimal
from datetime import datetime
from typing import Literal, Optional
from .signals import GraphSignal, MLSignal
from .ai import DeepSeekReasoning


class FinalSignal(BaseModel):
    timestamp: datetime
    direction: Literal["UP", "DOWN", "SKIP"]
    edge: float = Field(description="estimated_prob - implied_prob_polymarket")
    estimated_probability: float = Field(ge=0, le=1)
    implied_probability: float = Field(ge=0, le=1)
    kelly_fraction: float = Field(ge=0, le=0.25, description="capped at 25% of bankroll")
    usdc_amount: Decimal = Field(ge=Decimal("0"))
    graph_signal: Optional[GraphSignal] = None
    ml_signal: Optional[MLSignal] = None
    deepseek_v3: Optional[DeepSeekReasoning] = None
    deepseek_r1: Optional[DeepSeekReasoning] = None

    @model_validator(mode="after")
    def skip_means_zero(self) -> "FinalSignal":
        if self.direction == "SKIP":
            if self.usdc_amount != Decimal("0"):
                raise ValueError("SKIP signal must have usdc_amount=0")
            if self.kelly_fraction != 0.0:
                raise ValueError("SKIP signal must have kelly_fraction=0")
        return self

    @model_validator(mode="after")
    def positive_edge_for_trade(self) -> "FinalSignal":
        if self.direction != "SKIP" and self.edge <= 0:
            raise ValueError("Cannot trade with non-positive edge")
        return self


class TradeOrder(BaseModel):
    market_id: str
    token_id: str | None = Field(default=None, description="CLOB outcome token id — required for live orders")
    side: Literal["YES", "NO"]
    amount_usdc: Decimal = Field(gt=Decimal("0"))
    max_price: Decimal = Field(gt=Decimal("0"), le=Decimal("1"), description="slippage cap")
    signal_ref: FinalSignal

    @property
    def poly_side(self) -> str:
        return "BUY"


class TradeResult(BaseModel):
    order_id: str
    tx_hash: str = Field(default="")
    market_id: str
    side: Literal["YES", "NO"]
    filled_amount: Decimal
    avg_price: Decimal
    # "unfilled" = maker order rested but nobody took it (not an error);
    # "rejected" = exchange refused the order; "failed" = exception path
    status: Literal["filled", "partial", "failed", "paper", "unfilled", "rejected"]
    timestamp: datetime
    pnl: Optional[Decimal] = None

    @property
    def is_success(self) -> bool:
        return self.status in ("filled", "partial", "paper")


class Position(BaseModel):
    market_id: str
    side: Literal["YES", "NO"]
    amount_usdc: Decimal
    entry_price: Decimal
    opened_at: datetime
    order_id: str
    signal: FinalSignal

    @property
    def potential_payout(self) -> Decimal:
        if self.entry_price == 0:
            return Decimal("0")
        return self.amount_usdc / self.entry_price


class SessionStats(BaseModel):
    """
    total_pnl / realized_pnl are ALWAYS derived from the actual bankroll delta
    (current_bankroll - session_start_bankroll), never manually accumulated.
    In live mode current_bankroll comes from the real wallet/CLOB balance, so
    this can never drift into a number the account doesn't actually have.

    estimated_pnl is a SEPARATE diagnostic-only figure: the sum of what each
    resolved position was modeled to be worth (assumed clean fill at recorded
    price, modeled fee). In live mode it can legitimately diverge from the
    real pnl above — that divergence itself is useful signal (slippage,
    partial maker fills, fees not matching the model).
    """
    session_start: datetime
    session_start_bankroll: Decimal = Field(default=Decimal("0"))
    estimated_pnl: Decimal = Field(default=Decimal("0"))
    total_trades: int = Field(default=0)
    winning_trades: int = Field(default=0)
    skipped: int = Field(default=0)
    current_bankroll: Decimal = Field(default=Decimal("0"))
    peak_bankroll: Decimal = Field(default=Decimal("0"))

    @computed_field
    @property
    def total_pnl(self) -> Decimal:
        return self.current_bankroll - self.session_start_bankroll

    @computed_field
    @property
    def realized_pnl(self) -> Decimal:
        return self.total_pnl

    @computed_field
    @property
    def win_rate(self) -> float:
        if self.total_trades == 0:
            return 0.0
        return self.winning_trades / self.total_trades

    @computed_field
    @property
    def drawdown_pct(self) -> float:
        if self.peak_bankroll == 0:
            return 0.0
        return float((self.peak_bankroll - self.current_bankroll) / self.peak_bankroll)

    @computed_field
    @property
    def ev_per_trade(self) -> Decimal:
        if self.total_trades == 0:
            return Decimal("0")
        return self.total_pnl / self.total_trades
