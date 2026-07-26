"""
Official resolution-price feed for BTC 5m markets.

Polymarket resolves these markets against Chainlink's BTC/USD data stream —
NOT Binance spot. Using Binance for the price-to-beat introduces basis error
of several dollars, enough to flip a coin-flip slot.

Source priority:
1. Polymarket's own price endpoint (the exact numbers their UI/resolution uses):
   GET https://polymarket.com/api/crypto/crypto-price?symbol=btc&eventStartTime=<ISO>
   → {"openPrice": ..., "closePrice": ..., "completed": bool}
2. Chainlink BTC/USD aggregator on Polygon (on-chain, same oracle family).
3. Caller's fallback (Binance tick) if both fail.
"""
import asyncio
from datetime import datetime, timezone
from loguru import logger
import httpx

POLY_PRICE_URL = "https://polymarket.com/api/crypto/crypto-price"

# Chainlink BTC/USD aggregator (Polygon mainnet)
CHAINLINK_BTC_USD = "0xc907E116054Ad103354f2D350FD2514433D57F6f"
CHAINLINK_ABI = [
    {"inputs": [], "name": "latestRoundData",
     "outputs": [{"name": "roundId", "type": "uint80"}, {"name": "answer", "type": "int256"},
                 {"name": "startedAt", "type": "uint256"}, {"name": "updatedAt", "type": "uint256"},
                 {"name": "answeredInRound", "type": "uint80"}],
     "stateMutability": "view", "type": "function"},
    {"inputs": [], "name": "decimals",
     "outputs": [{"name": "", "type": "uint8"}],
     "stateMutability": "view", "type": "function"},
]


class ResolutionPriceFeed:
    def __init__(self) -> None:
        self._http = httpx.AsyncClient(
            timeout=6.0,
            headers={"User-Agent": "Mozilla/5.0 MIROFISH/1.0"},
        )
        self._chainlink = None  # lazy — reuses whatever RPC connects

    async def close(self) -> None:
        await self._http.aclose()

    async def get_slot_prices(self, event_start: datetime) -> dict | None:
        """Official open/close price for a slot. Returns
        {"open": float, "close": float, "completed": bool} or None."""
        iso = event_start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            resp = await self._http.get(
                POLY_PRICE_URL, params={"symbol": "btc", "eventStartTime": iso}
            )
            resp.raise_for_status()
            data = resp.json()
            if data.get("openPrice") is not None:
                return {
                    "open": float(data["openPrice"]),
                    "close": float(data["closePrice"]) if data.get("closePrice") is not None else None,
                    "completed": bool(data.get("completed", False)),
                }
        except Exception as e:
            logger.debug(f"Polymarket price endpoint failed: {e}")
        return None

    async def get_live_price(self) -> float | None:
        """Current BTC/USD per the resolution oracle family (Chainlink on Polygon)."""
        try:
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(None, self._read_chainlink)
        except Exception as e:
            logger.debug(f"Chainlink read failed: {e}")
            return None

    def _read_chainlink(self) -> float | None:
        try:
            if self._chainlink is None:
                from web3 import Web3
                from ..wallet.balance import POLYGON_RPCS
                from ..config import settings
                rpcs = [settings.polygon_rpc_url] + [r for r in POLYGON_RPCS if r != settings.polygon_rpc_url]
                for rpc in rpcs:
                    try:
                        w3 = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": 6}))
                        if w3.is_connected():
                            self._chainlink = w3.eth.contract(
                                address=Web3.to_checksum_address(CHAINLINK_BTC_USD),
                                abi=CHAINLINK_ABI,
                            )
                            self._chainlink_decimals = self._chainlink.functions.decimals().call()
                            break
                    except Exception:
                        continue
            if self._chainlink is None:
                return None
            rd = self._chainlink.functions.latestRoundData().call()
            return float(rd[1]) / 10 ** self._chainlink_decimals
        except Exception as e:
            logger.debug(f"Chainlink contract read error: {e}")
            self._chainlink = None  # force RPC re-discovery next call
            return None
