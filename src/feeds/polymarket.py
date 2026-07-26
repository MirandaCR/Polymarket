import asyncio
import math
import random
import time
import httpx
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from typing import Callable, Awaitable
from loguru import logger
from ..models import PolyMarket


GAMMA_BASE = "https://gamma-api.polymarket.com"
CLOB_BASE = "https://clob.polymarket.com"

BTC_TICKER_KEYWORDS = ("btc", "bitcoin")
FIVE_MIN_KEYWORDS = ("5-minute", "5 minute", "5 min", "5min", "five minute", "up or down")
# Mercados 5m cierran en <10 min; usamos esto como guarda dura
MAX_5M_MARKET_DURATION_SEC = 600


class PolymarketFeed:
    def __init__(
        self,
        on_market: Callable[[PolyMarket], Awaitable[None]],
        # 1.5s polling — Polymarket is the PRIMARY data source; at 3s the
        # dashboard visibly lagged their UI. Two lightweight slug lookups per
        # poll stays well within public API courtesy limits.
        poll_interval: float = 1.5,
    ):
        self._on_market = on_market
        self._poll_interval = poll_interval
        self._running = False
        self._current_market: PolyMarket | None = None
        self._client = httpx.AsyncClient(timeout=10.0)
        self._mock_cycle_start: datetime | None = None
        self._mock_cycle_id: int = 0
        # baseline mock price seeded slightly biased to test edge
        self._mock_base_yes = 0.52

    async def start(self) -> None:
        self._running = True
        logger.info("PolymarketFeed starting")
        while self._running:
            try:
                await self._poll()
            except Exception as e:
                logger.warning(f"PolymarketFeed poll error: {e}")
            await asyncio.sleep(self._poll_interval)

    async def stop(self) -> None:
        self._running = False
        await self._client.aclose()

    async def _poll(self) -> None:
        markets = await self._fetch_btc_5m_markets()
        tradeable = [m for m in markets if m.is_tradeable]
        if not tradeable:
            return
        # Always track the single market closest to expiring — this is the
        # one Polymarket's own UI shows as the "current" 5m slot.
        market = min(tradeable, key=lambda m: m.seconds_remaining)
        if (
            self._current_market is None
            or self._current_market.market_id != market.market_id
            # 0.002 (one fifth of a tick) — forward nearly every real price
            # change so the dashboard tracks Polymarket's UI without lag
            or abs(float(self._current_market.yes_price - market.yes_price)) > 0.002
        ):
            self._current_market = market
            await self._on_market(market)

    async def _fetch_btc_5m_markets(self) -> list[PolyMarket]:
        # Polymarket's recurring 5-minute BTC markets follow a deterministic slug:
        # btc-updown-5m-<epoch_aligned_to_5min>. They live under the
        # "btc-up-or-down-5m" series and are NOT reliably surfaced by the generic
        # /markets?active=true&closed=false listing (buried among thousands of
        # markets), so a keyword scan over that endpoint almost always misses them.
        result = await self._fetch_by_slug()
        if result:
            return result

        # Fallback: keyword scan over the generic active markets list, in case
        # Polymarket changes the slug scheme.
        result = await self._fetch_by_keyword_scan()
        if result:
            return result

        logger.debug("No real BTC 5m markets found (slug + keyword scan) — using mock")
        return self._get_mock_market()

    async def _fetch_by_slug(self) -> list[PolyMarket]:
        now_epoch = int(time.time())
        slot_start = (now_epoch // 300) * 300
        # Check current slot and the next one (covers the boundary right as one closes)
        candidates = [slot_start, slot_start + 300]
        result: list[PolyMarket] = []
        for epoch in candidates:
            slug = f"btc-updown-5m-{epoch}"
            try:
                resp = await self._client.get(f"{GAMMA_BASE}/markets", params={"slug": slug})
                resp.raise_for_status()
                data = resp.json()
                markets_raw = data if isinstance(data, list) else data.get("markets", [])
                for m in markets_raw:
                    parsed = self._parse_market(m)
                    if parsed and parsed.seconds_remaining <= MAX_5M_MARKET_DURATION_SEC:
                        result.append(parsed)
            except Exception as e:
                logger.debug(f"Gamma slug lookup error ({slug}): {e}")
        return result

    async def _fetch_by_keyword_scan(self) -> list[PolyMarket]:
        try:
            resp = await self._client.get(
                f"{GAMMA_BASE}/markets",
                params={"active": "true", "closed": "false", "limit": 50},
            )
            resp.raise_for_status()
            data = resp.json()
            markets_raw = data if isinstance(data, list) else data.get("markets", [])

            result = []
            for m in markets_raw:
                question = (m.get("question") or m.get("title") or "").lower()
                has_btc = any(kw in question for kw in BTC_TICKER_KEYWORDS)
                has_5m = any(kw in question for kw in FIVE_MIN_KEYWORDS)
                if not (has_btc and has_5m):
                    continue
                parsed = self._parse_market(m)
                if parsed and parsed.seconds_remaining <= MAX_5M_MARKET_DURATION_SEC:
                    result.append(parsed)
            return result
        except Exception as e:
            logger.debug(f"Gamma keyword scan error: {e}")
            return []

    def _parse_market(self, m: dict) -> PolyMarket | None:
        try:
            end_date_str = m.get("endDate") or m.get("end_date_iso") or ""
            if not end_date_str:
                return None
            closes_at = datetime.fromisoformat(end_date_str.replace("Z", "+00:00"))

            # Gamma API returns `outcomes` and `outcomePrices` as JSON-ENCODED STRINGS
            # (e.g. '["Up", "Down"]' / '["0.505", "0.495"]'), not lists of dicts.
            import json
            yes_price = Decimal("0.5")
            no_price = Decimal("0.5")
            try:
                raw_outcomes = m.get("outcomes", [])
                raw_prices = m.get("outcomePrices", [])
                outcomes = json.loads(raw_outcomes) if isinstance(raw_outcomes, str) else raw_outcomes
                prices = json.loads(raw_prices) if isinstance(raw_prices, str) else raw_prices
                if isinstance(outcomes, list) and isinstance(prices, list) and len(outcomes) >= 2 and len(prices) >= 2:
                    # Match by label so ordering assumptions never silently invert YES/NO
                    up_idx = next(
                        (i for i, o in enumerate(outcomes) if str(o).lower() in ("up", "yes")), 0
                    )
                    down_idx = 1 - up_idx if len(outcomes) == 2 else next(
                        (i for i, o in enumerate(outcomes) if str(o).lower() in ("down", "no")), 1
                    )
                    yes_price = Decimal(str(prices[up_idx]))
                    no_price = Decimal(str(prices[down_idx]))
            except Exception as e:
                logger.debug(f"outcomes/outcomePrices parse error: {e}")

            # clobTokenIds: JSON-encoded array "[yes_token_id, no_token_id]".
            # Required to place real orders — market_id/conditionId is NOT tradeable.
            yes_token_id: str | None = None
            no_token_id: str | None = None
            raw_token_ids = m.get("clobTokenIds") or m.get("clob_token_ids")
            if raw_token_ids:
                try:
                    parsed_ids = json.loads(raw_token_ids) if isinstance(raw_token_ids, str) else raw_token_ids
                    if isinstance(parsed_ids, list) and len(parsed_ids) >= 2:
                        yes_token_id = str(parsed_ids[0])
                        no_token_id = str(parsed_ids[1])
                except Exception as e:
                    logger.debug(f"clobTokenIds parse error: {e}")

            # Per-market economics — read from the API, never hardcoded.
            # feeSchedule.rate is the crypto_fees_v2 taker rate (e.g. 0.07).
            fee_schedule = m.get("feeSchedule") or {}
            taker_fee_rate = 0.0
            if m.get("feesEnabled") and isinstance(fee_schedule, dict):
                taker_fee_rate = float(fee_schedule.get("rate") or 0.0)

            event_start: datetime | None = None
            raw_start = m.get("eventStartTime")
            if not raw_start:
                events = m.get("events") or []
                if events and isinstance(events, list):
                    raw_start = events[0].get("startTime")
            if raw_start:
                try:
                    event_start = datetime.fromisoformat(str(raw_start).replace("Z", "+00:00"))
                except Exception:
                    pass

            return PolyMarket(
                market_id=str(m.get("id") or m.get("conditionId") or ""),
                question=m.get("question") or m.get("title") or "",
                yes_price=yes_price,
                no_price=no_price,
                closes_at=closes_at,
                liquidity_usdc=Decimal(str(m.get("liquidityNum") or m.get("liquidity") or 0)),
                volume_24h=Decimal(str(m.get("volume24hr") or 0)),
                yes_token_id=yes_token_id,
                no_token_id=no_token_id,
                taker_fee_rate=taker_fee_rate,
                min_order_shares=float(m.get("orderMinSize") or 5.0),
                tick_size=float(m.get("orderPriceMinTickSize") or 0.01),
                best_bid=float(m["bestBid"]) if m.get("bestBid") is not None else None,
                best_ask=float(m["bestAsk"]) if m.get("bestAsk") is not None else None,
                neg_risk=bool(m.get("negRisk", False)),
                event_start_time=event_start,
            )
        except Exception as e:
            logger.debug(f"Market parse error: {e}")
            return None

    def _get_mock_market(self) -> list[PolyMarket]:
        now = datetime.now(tz=timezone.utc)

        # Align to real Polymarket 5-minute clock slots (:00, :05, :10, ...)
        total_seconds = now.hour * 3600 + now.minute * 60 + now.second
        slot_start_sec = (total_seconds // 300) * 300
        slot_end_sec = slot_start_sec + 300

        slot_start = now.replace(
            hour=slot_start_sec // 3600,
            minute=(slot_start_sec % 3600) // 60,
            second=0, microsecond=0,
        )
        slot_end = slot_start + timedelta(seconds=300)

        # Detect slot change and reseed
        cycle_key = f"{slot_start.hour}_{slot_start.minute}"
        if not hasattr(self, '_cycle_key') or self._cycle_key != cycle_key:
            self._cycle_key = cycle_key
            self._mock_cycle_id += 1
            self._mock_cycle_start = slot_start
            self._mock_base_yes = 0.45 + random.random() * 0.10

        seconds_into_slot = (now - slot_start).total_seconds()
        t = seconds_into_slot
        noise = (random.random() - 0.5) * 0.02
        wave = math.sin(t / 30.0) * 0.04
        yes = max(0.05, min(0.95, self._mock_base_yes + wave + noise))
        no = 1.0 - yes

        slot_label = f"{slot_start.strftime('%H:%M')}-{slot_end.strftime('%H:%M')} UTC"
        return [PolyMarket(
            market_id=f"mock_btc_5m_{self._mock_cycle_id}",
            question=f"BTC Up or Down 5m · {slot_label} (paper mock)",
            yes_price=Decimal(str(round(yes, 3))),
            no_price=Decimal(str(round(no, 3))),
            closes_at=slot_end,
            liquidity_usdc=Decimal("500"),
            volume_24h=Decimal("2000"),
            # Mirror real BTC 5m market economics so paper results transfer to live
            taker_fee_rate=0.07,
            min_order_shares=5.0,
            tick_size=0.01,
            event_start_time=slot_start,
        )]

    async def get_orderbook(self, market_id: str) -> dict:
        try:
            resp = await self._client.get(f"{CLOB_BASE}/book", params={"token_id": market_id})
            resp.raise_for_status()
            return resp.json()
        except Exception:
            return {}

    @property
    def current_market(self) -> PolyMarket | None:
        return self._current_market
