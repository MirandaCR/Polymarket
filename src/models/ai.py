from pydantic import BaseModel, Field
from datetime import datetime
from typing import Literal


class NewsItem(BaseModel):
    title: str
    sentiment: Literal["bullish", "bearish", "neutral"]
    published_at: datetime


class LLMContext(BaseModel):
    timestamp: datetime
    fear_greed_index: int = Field(ge=0, le=100)
    fear_greed_label: str
    news_sentiment_score: float = Field(ge=-1, le=1, description="aggregated from headlines")
    headlines: list[NewsItem] = Field(default_factory=list)
    macro_note: str = Field(default="")
    cached: bool = Field(default=False, description="True if this is a cached context")


class DeepSeekReasoning(BaseModel):
    timestamp: datetime
    model: Literal["deepseek-reasoner", "deepseek-chat"]
    direction: Literal["UP", "DOWN", "SKIP"]
    confidence_multiplier: float = Field(ge=0.5, le=1.5, description="adjusts ML probability")
    reasoning: str = Field(description="chain-of-thought from model")
    tokens_used: int = Field(default=0)
    latency_ms: int = Field(default=0)

    @property
    def is_skip(self) -> bool:
        return self.direction == "SKIP"
