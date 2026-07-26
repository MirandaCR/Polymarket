from pydantic import BaseModel, Field, model_validator
from datetime import datetime
from typing import Literal
from .market import BTCCandle


class TechnicalFeatures(BaseModel):
    timestamp: datetime
    rsi_14: float = Field(ge=0, le=100)
    macd: float
    macd_signal: float
    macd_hist: float
    vwap: float
    price_vs_vwap_pct: float
    volume_ratio: float = Field(description="current vol / avg 20-period vol")
    bb_position: float = Field(description="position within Bollinger Bands 0=lower 1=upper")
    atr_pct: float = Field(description="ATR as % of price")
    ob_imbalance: float = Field(ge=-1, le=1, description="order book imbalance")
    candles: list[BTCCandle] = Field(description="last N candles used")
    # -- v2: slot state + short-horizon momentum (the most predictive info for
    #    a 5-minute binary; previously logged but never fed to the model) --
    slot_move_pct: float = Field(default=0.0, description="(price - slot open)/open %")
    secs_remaining_norm: float = Field(default=0.0, description="seconds left / 300")
    mom_1m_pct: float = Field(default=0.0, description="1-minute momentum %")
    mom_3m_pct: float = Field(default=0.0, description="3-minute momentum %")
    rvol_5m_pct: float = Field(default=0.0, description="realized vol of last five 1m returns %")
    # -- v3: live microstructure (lead-lag + order flow) --
    btc_ret_15s_pct: float = Field(default=0.0, description="BTC move last ~15s %")
    yes_chg_15s: float = Field(default=0.0, description="Polymarket YES price change last ~15s")
    flow_imb_60s: float = Field(default=0.0, ge=-1, le=1, description="taker buy-sell imbalance 60s")
    # -- v4: 1-minute frame ("multiframe") indicators --
    rsi_14_1m: float = Field(default=50.0, description="RSI-14 on 1m closes")
    macd_hist_1m: float = Field(default=0.0, description="MACD histogram on 1m closes")
    bb_position_1m: float = Field(default=0.5, description="Bollinger position on 1m closes")
    # -- v5: Polymarket order book --
    pm_book_imb: float = Field(default=0.0, ge=-1, le=1, description="YES book depth imbalance")
    pm_spread: float = Field(default=0.01, description="YES best ask - best bid")

    @property
    def is_oversold(self) -> bool:
        return self.rsi_14 < 30

    @property
    def is_overbought(self) -> bool:
        return self.rsi_14 > 70

    @property
    def macd_bullish(self) -> bool:
        return self.macd > self.macd_signal and self.macd_hist > 0


class GraphSignal(BaseModel):
    timestamp: datetime
    node_class: Literal["bear", "bull", "catalyst", "hub", "median"]
    edge_score: float = Field(ge=-1, le=1, description="negative=bear positive=bull")
    confidence: float = Field(ge=0, le=1)
    active_nodes: int = Field(description="number of nodes in current graph")
    bear_paths: int
    bull_paths: int
    convergence: float = Field(ge=0, le=1)

    @property
    def directional_bias(self) -> Literal["UP", "DOWN", "NEUTRAL"]:
        if self.edge_score > 0.2 and self.confidence > 0.5:
            return "UP"
        if self.edge_score < -0.2 and self.confidence > 0.5:
            return "DOWN"
        return "NEUTRAL"


class MLSignal(BaseModel):
    timestamp: datetime
    direction: Literal["UP", "DOWN", "SKIP"]
    probability: float = Field(ge=0, le=1, description="calibrated probability of direction")
    model_version: str = Field(default="xgb_v1")
    top_features: list[str] = Field(default_factory=list)

    @property
    def is_actionable(self) -> bool:
        return self.direction != "SKIP" and self.probability > 0.55

    @model_validator(mode="after")
    def skip_has_neutral_prob(self) -> "MLSignal":
        if self.direction == "SKIP" and self.probability > 0.6:
            raise ValueError("SKIP signal should not have high probability")
        return self
