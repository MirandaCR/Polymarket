import asyncio
import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Callable, Awaitable
import websockets
from loguru import logger
from ..models import BTCCandle, OrderBook


STREAMS = "btcusdt@kline_5m/btcusdt@kline_1m/btcusdt@depth20@100ms/btcusdt@ticker/btcusdt@trade"

# Host rotation — api.binance.com and stream.binance.com return HTTP 451 in
# geo-restricted regions; binance.vision is Binance's public market-data host
# that stays available there. Tried in order until one connects.
WS_HOSTS = [
    "wss://data-stream.binance.vision",
    "wss://stream.binance.com:9443",
]
REST_HOSTS = [
    "https://data-api.binance.vision",
    "https://api.binance.com",
    "https://api1.binance.com",
]


class BinanceFeed:
    def __init__(
        self,
        on_candle: Callable[[BTCCandle], Awaitable[None]],
        on_orderbook: Callable[[OrderBook], Awaitable[None]],
        on_tick: Callable[[dict], Awaitable[None]] | None = None,
        on_candle_1m: Callable[[BTCCandle], Awaitable[None]] | None = None,
        on_flow: Callable[[float, bool], None] | None = None,
    ):
        self._on_candle = on_candle
        self._on_orderbook = on_orderbook
        self._on_tick = on_tick
        self._on_candle_1m = on_candle_1m
        self._on_flow = on_flow  # (qty, is_taker_buy) per trade — sync, cheap
        self._running = False
        self._last_candle: BTCCandle | None = None
        self._candle_buffer: list[BTCCandle] = []
        self._last_ticker_emit = 0.0

    async def start(self) -> None:
        self._running = True
        logger.info("BinanceFeed starting — combined stream")
        host_idx = 0
        while self._running:
            host = WS_HOSTS[host_idx % len(WS_HOSTS)]
            try:
                await self._connect(host)
            except Exception as e:
                logger.warning(f"BinanceFeed ({host}) reconnecting in 3s: {e}")
                host_idx += 1  # rotate host on failure (handles geo-block 451)
                await asyncio.sleep(3)

    async def stop(self) -> None:
        self._running = False

    async def _connect(self, host: str) -> None:
        url = f"{host}/stream?streams={STREAMS}"
        async with websockets.connect(url, ping_interval=20, ping_timeout=10) as ws:
            logger.success(f"BinanceFeed connected via {host}")
            async for raw in ws:
                if not self._running:
                    break
                try:
                    msg = json.loads(raw)
                    stream = msg.get("stream", "")
                    data = msg.get("data", {})

                    if "kline" in stream:
                        await self._handle_kline(data)
                    elif "depth" in stream:
                        await self._handle_depth(data)
                    elif "@trade" in stream:
                        await self._handle_trade(data)
                    elif "ticker" in stream:
                        await self._handle_ticker(data)
                except Exception as e:
                    logger.debug(f"BinanceFeed parse error: {e}")

    async def _handle_kline(self, data: dict) -> None:
        k = data.get("k", {})
        if not k.get("x", False):
            return

        candle = BTCCandle(
            timestamp=datetime.fromtimestamp(k["t"] / 1000, tz=timezone.utc),
            open=Decimal(str(k["o"])),
            high=Decimal(str(k["h"])),
            low=Decimal(str(k["l"])),
            close=Decimal(str(k["c"])),
            volume=Decimal(str(k["v"])),
            interval=k.get("i", "5m"),
        )

        # 1m candles feed the short-horizon momentum features (v2)
        if k.get("i") == "1m":
            if self._on_candle_1m is not None:
                await self._on_candle_1m(candle)
            return

        self._last_candle = candle
        self._candle_buffer.append(candle)
        if len(self._candle_buffer) > 200:
            self._candle_buffer = self._candle_buffer[-200:]

        logger.debug(f"Candle closed: {candle.close} ({'▲' if candle.is_bullish else '▼'})")
        await self._on_candle(candle)

    async def _handle_trade(self, data: dict) -> None:
        """Per-trade price feed — MUCH livelier than the 1/s @ticker stream.
        Throttled to ~4 Hz so the dashboard price genuinely 'breathes' without
        flooding the WebSocket. 24h stats are merged from the ticker cache."""
        # Order-flow forwarding (EVERY trade, unthrottled — feeds the v3
        # flow-imbalance feature). m=true means the buyer was the maker,
        # i.e. the AGGRESSOR was selling.
        if self._on_flow is not None:
            try:
                self._on_flow(float(data.get("q", 0)), not data.get("m", False))
            except Exception:
                pass
        if self._on_tick is None:
            return
        import time
        now = time.monotonic()
        if now - self._last_ticker_emit < 0.25:
            return
        self._last_ticker_emit = now
        try:
            stats = getattr(self, "_last_24h_stats", {})
            await self._on_tick({
                "price": float(data.get("p", 0)),
                "change_24h": stats.get("change_24h", 0.0),
                "change_pct_24h": stats.get("change_pct_24h", 0.0),
                "volume_24h": stats.get("volume_24h", 0.0),
                "high_24h": stats.get("high_24h", 0.0),
                "low_24h": stats.get("low_24h", 0.0),
            })
        except Exception:
            pass

    async def _handle_ticker(self, data: dict) -> None:
        # Cache 24h stats for the trade-stream emitter; also acts as a
        # fallback price source if the trade stream goes quiet for >2s.
        try:
            self._last_24h_stats = {
                "change_24h": float(data.get("p", 0)),
                "change_pct_24h": float(data.get("P", 0)),
                "volume_24h": float(data.get("v", 0)),
                "high_24h": float(data.get("h", 0)),
                "low_24h": float(data.get("l", 0)),
            }
        except Exception:
            return
        if self._on_tick is None:
            return
        import time
        now = time.monotonic()
        if now - self._last_ticker_emit < 2.0:
            return
        self._last_ticker_emit = now
        try:
            await self._on_tick({"price": float(data.get("c", 0)), **self._last_24h_stats})
        except Exception:
            pass

    async def _handle_depth(self, data: dict) -> None:
        bids = [(Decimal(str(p)), Decimal(str(s))) for p, s in data.get("bids", [])[:20]]
        asks = [(Decimal(str(p)), Decimal(str(s))) for p, s in data.get("asks", [])[:20]]
        ob = OrderBook(
            timestamp=datetime.now(tz=timezone.utc),
            bids=sorted(bids, key=lambda x: x[0], reverse=True),
            asks=sorted(asks, key=lambda x: x[0]),
        )
        await self._on_orderbook(ob)

    @property
    def buffer(self) -> list[BTCCandle]:
        return self._candle_buffer.copy()

    async def fetch_historical(self, limit: int = 100, interval: str = "5m") -> list[BTCCandle]:
        import httpx
        params = {"symbol": "BTCUSDT", "interval": interval, "limit": limit}
        last_error: Exception | None = None
        async with httpx.AsyncClient(timeout=15.0) as client:
            for host in REST_HOSTS:
                try:
                    resp = await client.get(f"{host}/api/v3/klines", params=params)
                    resp.raise_for_status()
                    candles = []
                    for k in resp.json():
                        candles.append(BTCCandle(
                            timestamp=datetime.fromtimestamp(k[0] / 1000, tz=timezone.utc),
                            open=Decimal(str(k[1])),
                            high=Decimal(str(k[2])),
                            low=Decimal(str(k[3])),
                            close=Decimal(str(k[4])),
                            volume=Decimal(str(k[5])),
                            interval=interval,
                        ))
                    if interval == "5m":
                        self._candle_buffer = candles
                    logger.info(f"Loaded {len(candles)} historical {interval} candles via {host}")
                    return candles
                except Exception as e:
                    last_error = e
                    logger.warning(f"Historical fetch failed on {host}: {e}")
        raise last_error or RuntimeError("all Binance REST hosts failed")
