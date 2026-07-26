import asyncio
import re
from datetime import datetime, timezone, timedelta
from typing import Literal
from xml.etree import ElementTree as ET
import httpx
from loguru import logger
from ..config import settings
from ..models import LLMContext
from ..models.ai import NewsItem


# ── lightweight keyword sentiment ─────────────────────────────────────────────
BULL_WORDS = {
    "surge", "rally", "soar", "bull", "bullish", "moon", "breakout", "pump",
    "gain", "rise", "jump", "high", "record", "ath", "buy", "accumulate",
    "adoption", "approve", "approved", "etf", "inflow", "support",
    "upgrade", "partnership", "launch", "milestone", "growth", "boost",
}
BEAR_WORDS = {
    "crash", "dump", "plunge", "bear", "bearish", "fall", "drop", "decline",
    "loss", "low", "sell", "selloff", "liquidation", "liquidated", "hack",
    "exploit", "scam", "ban", "banned", "reject", "rejected", "outflow",
    "warning", "fear", "fud", "collapse", "bankrupt", "lawsuit", "fine",
}


def _score_text(text: str) -> tuple[Literal["bullish", "bearish", "neutral"], float]:
    text_l = text.lower()
    words = re.findall(r"\b[a-z]+\b", text_l)
    pos = sum(1 for w in words if w in BULL_WORDS)
    neg = sum(1 for w in words if w in BEAR_WORDS)
    total = pos + neg
    if total == 0:
        return "neutral", 0.0
    if pos > neg:
        return "bullish", pos / total
    if neg > pos:
        return "bearish", -(neg / total)
    return "neutral", 0.0


# ── feed sources ──────────────────────────────────────────────────────────────
NEWSAPI_URL = "https://newsapi.org/v2/everything"
COINDESK_RSS = "https://www.coindesk.com/arc/outboundfeeds/rss/"
COINTELEGRAPH_RSS = "https://cointelegraph.com/rss/tag/bitcoin"


class ContextFetcher:
    """Fetches macro context in background, caches for 5 minutes.
    Sources: Fear & Greed + NewsAPI (primary) + Coindesk/Cointelegraph RSS (fallback)."""

    def __init__(self) -> None:
        self._cache: LLMContext | None = None
        self._cache_ts: datetime | None = None
        self._ttl = timedelta(minutes=5)
        self._client = httpx.AsyncClient(
            timeout=8.0,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 MIROFISH/1.0"},
        )
        self._running = False
        self._newsapi_exhausted = False

    async def start(self) -> None:
        self._running = True
        logger.info("ContextFetcher starting background loop")
        while self._running:
            try:
                ctx = await self._fetch_all()
                self._cache = ctx
                self._cache_ts = datetime.now(tz=timezone.utc)
                logger.debug(
                    f"Context updated: F&G={ctx.fear_greed_index} "
                    f"sentiment={ctx.news_sentiment_score:+.2f} "
                    f"headlines={len(ctx.headlines)}"
                )
            except Exception as e:
                logger.warning(f"ContextFetcher update error: {e}")
            await asyncio.sleep(300)

    async def stop(self) -> None:
        self._running = False
        await self._client.aclose()

    def get(self) -> LLMContext:
        if self._cache is not None:
            cached = self._cache.model_copy()
            cached.cached = True
            return cached
        return self._default_context()

    async def _fetch_all(self) -> LLMContext:
        fg_task = asyncio.create_task(self._fetch_fear_greed())
        news_task = asyncio.create_task(self._fetch_news())
        fg, news = await asyncio.gather(fg_task, news_task, return_exceptions=True)

        if isinstance(fg, Exception):
            fg = (50, "Neutral")
        if isinstance(news, Exception):
            logger.debug(f"News fetch failed: {news}")
            news = (0.0, [])

        fg_index, fg_label = fg
        news_score, news_items = news

        return LLMContext(
            timestamp=datetime.now(tz=timezone.utc),
            fear_greed_index=fg_index,
            fear_greed_label=fg_label,
            news_sentiment_score=news_score,
            headlines=news_items,
        )

    async def _fetch_fear_greed(self) -> tuple[int, str]:
        resp = await self._client.get("https://api.alternative.me/fng/?limit=1")
        resp.raise_for_status()
        data = resp.json()["data"][0]
        return int(data["value"]), data["value_classification"]

    # ── News orchestration ────────────────────────────────────────────────────

    async def _fetch_news(self) -> tuple[float, list[NewsItem]]:
        # Try NewsAPI first if key available and not exhausted
        if settings.newsapi_key and not self._newsapi_exhausted:
            try:
                return await self._fetch_newsapi()
            except _NewsAPIQuotaExhausted:
                logger.warning("NewsAPI quota exhausted — switching to RSS fallback for this session")
                self._newsapi_exhausted = True
            except Exception as e:
                logger.debug(f"NewsAPI failed ({e}) — falling back to RSS")

        # Fallback / no key: RSS
        return await self._fetch_rss()

    # ── NewsAPI.org ───────────────────────────────────────────────────────────

    async def _fetch_newsapi(self) -> tuple[float, list[NewsItem]]:
        resp = await self._client.get(
            NEWSAPI_URL,
            params={
                "q": "bitcoin OR BTC",
                "sortBy": "publishedAt",
                "language": "en",
                "pageSize": 10,
                "apiKey": settings.newsapi_key,
            },
        )
        if resp.status_code == 429:
            raise _NewsAPIQuotaExhausted()
        resp.raise_for_status()

        data = resp.json()
        if data.get("status") == "error":
            code = data.get("code", "")
            if code in ("rateLimited", "maximumResultsReached"):
                raise _NewsAPIQuotaExhausted()
            raise RuntimeError(f"NewsAPI error: {data.get('message')}")

        articles = data.get("articles", [])[:10]
        items: list[NewsItem] = []
        scores: list[float] = []
        for a in articles:
            title = a.get("title") or ""
            desc = a.get("description") or ""
            sentiment, score = _score_text(f"{title} {desc}")
            scores.append(score)
            try:
                pub = datetime.fromisoformat(a["publishedAt"].replace("Z", "+00:00"))
            except Exception:
                pub = datetime.now(tz=timezone.utc)
            items.append(NewsItem(title=title, sentiment=sentiment, published_at=pub))

        avg = sum(scores) / len(scores) if scores else 0.0
        return avg, items

    # ── RSS fallback (Coindesk + Cointelegraph) ───────────────────────────────

    async def _fetch_rss(self) -> tuple[float, list[NewsItem]]:
        coindesk = asyncio.create_task(self._fetch_one_rss(COINDESK_RSS))
        cointel = asyncio.create_task(self._fetch_one_rss(COINTELEGRAPH_RSS))
        results = await asyncio.gather(coindesk, cointel, return_exceptions=True)

        all_items: list[NewsItem] = []
        for r in results:
            if isinstance(r, Exception):
                logger.debug(f"RSS source failed: {r}")
                continue
            all_items.extend(r)

        # Filter BTC-related, dedupe, take 10 most recent
        btc_items = [i for i in all_items if self._is_btc_related(i.title)]
        btc_items.sort(key=lambda x: x.published_at, reverse=True)
        seen: set[str] = set()
        unique: list[NewsItem] = []
        for i in btc_items:
            key = i.title.lower()[:60]
            if key in seen:
                continue
            seen.add(key)
            unique.append(i)
            if len(unique) >= 10:
                break

        scores = [
            -1.0 if i.sentiment == "bearish"
            else 1.0 if i.sentiment == "bullish"
            else 0.0
            for i in unique
        ]
        avg = sum(scores) / len(scores) if scores else 0.0
        return avg, unique

    async def _fetch_one_rss(self, url: str) -> list[NewsItem]:
        resp = await self._client.get(url)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        items: list[NewsItem] = []
        for item in root.iter("item"):
            title_el = item.find("title")
            date_el = item.find("pubDate")
            if title_el is None:
                continue
            title = (title_el.text or "").strip()
            sentiment, _ = _score_text(title)
            try:
                from email.utils import parsedate_to_datetime
                pub = parsedate_to_datetime(date_el.text) if date_el is not None and date_el.text else datetime.now(tz=timezone.utc)
                if pub.tzinfo is None:
                    pub = pub.replace(tzinfo=timezone.utc)
            except Exception:
                pub = datetime.now(tz=timezone.utc)
            items.append(NewsItem(title=title, sentiment=sentiment, published_at=pub))
        return items

    @staticmethod
    def _is_btc_related(title: str) -> bool:
        t = title.lower()
        return any(k in t for k in ("bitcoin", "btc ", " btc", "btc.", "btc,"))

    def _default_context(self) -> LLMContext:
        return LLMContext(
            timestamp=datetime.now(tz=timezone.utc),
            fear_greed_index=50,
            fear_greed_label="Neutral",
            news_sentiment_score=0.0,
            headlines=[],
            cached=True,
        )


class _NewsAPIQuotaExhausted(Exception):
    pass
