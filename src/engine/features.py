from datetime import datetime, timezone
import numpy as np
from loguru import logger
from ..models import BTCCandle, OrderBook, TechnicalFeatures


def _closes(candles: list[BTCCandle]) -> np.ndarray:
    return np.array([float(c.close) for c in candles])


def _volumes(candles: list[BTCCandle]) -> np.ndarray:
    return np.array([float(c.volume) for c in candles])


def calc_rsi(closes: np.ndarray, period: int = 14) -> float:
    if len(closes) < period + 1:
        return 50.0
    deltas = np.diff(closes)
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)
    avg_gain = np.mean(gains[-period:])
    avg_loss = np.mean(losses[-period:])
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return float(100 - 100 / (1 + rs))


def calc_ema(closes: np.ndarray, period: int) -> np.ndarray:
    if len(closes) == 0:
        return np.array([])
    ema = np.zeros(len(closes))
    ema[0] = closes[0]
    k = 2 / (period + 1)
    for i in range(1, len(closes)):
        ema[i] = closes[i] * k + ema[i - 1] * (1 - k)
    return ema


def calc_macd(closes: np.ndarray) -> tuple[float, float, float]:
    if len(closes) < 26:
        return 0.0, 0.0, 0.0
    ema12 = calc_ema(closes, 12)
    ema26 = calc_ema(closes, 26)
    macd_line = ema12 - ema26
    signal_line = calc_ema(macd_line, 9)
    hist = macd_line[-1] - signal_line[-1]
    return float(macd_line[-1]), float(signal_line[-1]), float(hist)


def calc_vwap(candles: list[BTCCandle]) -> float:
    if not candles:
        return 0.0
    typical = np.array([float((c.high + c.low + c.close) / 3) for c in candles])
    vols = _volumes(candles)
    total_vol = np.sum(vols)
    if total_vol == 0:
        return float(typical[-1])
    return float(np.sum(typical * vols) / total_vol)


def calc_bollinger(closes: np.ndarray, period: int = 20) -> float:
    if len(closes) < period:
        return 0.5
    window = closes[-period:]
    mid = np.mean(window)
    std = np.std(window)
    if std == 0:
        return 0.5
    upper = mid + 2 * std
    lower = mid - 2 * std
    current = closes[-1]
    band_range = upper - lower
    if band_range == 0:
        return 0.5
    return float(np.clip((current - lower) / band_range, 0, 1))


def calc_atr_pct(candles: list[BTCCandle], period: int = 14) -> float:
    if len(candles) < 2:
        return 0.0
    trs = []
    for i in range(1, len(candles)):
        high = float(candles[i].high)
        low = float(candles[i].low)
        prev_close = float(candles[i - 1].close)
        trs.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))
    atr = np.mean(trs[-period:])
    price = float(candles[-1].close)
    return float(atr / price * 100) if price > 0 else 0.0


def calc_slot_momentum_features(
    closes_1m: np.ndarray | None,
    last_price: float | None,
    slot_open: float | None,
    seconds_remaining: float | None,
) -> dict:
    """v2 slot-state + short-momentum features. Shared shape with the
    historical dataset generator (pretrain.py) — keep them in sync."""
    out = {
        "slot_move_pct": 0.0, "secs_remaining_norm": 0.0,
        "mom_1m_pct": 0.0, "mom_3m_pct": 0.0, "rvol_5m_pct": 0.0,
    }
    if slot_open and last_price and slot_open > 0:
        out["slot_move_pct"] = (last_price - slot_open) / slot_open * 100
    if seconds_remaining is not None:
        out["secs_remaining_norm"] = max(0.0, min(1.0, seconds_remaining / 300.0))
    if closes_1m is not None and len(closes_1m) >= 2 and last_price:
        ref = last_price
        if closes_1m[-1] > 0:
            out["mom_1m_pct"] = (ref - closes_1m[-1]) / closes_1m[-1] * 100
        if len(closes_1m) >= 3 and closes_1m[-3] > 0:
            out["mom_3m_pct"] = (ref - closes_1m[-3]) / closes_1m[-3] * 100
        if len(closes_1m) >= 6:
            rets = np.diff(closes_1m[-6:]) / closes_1m[-6:-1] * 100
            out["rvol_5m_pct"] = float(np.std(rets))
    return out


class FeatureEngine:
    def __init__(self) -> None:
        self._last_ob: OrderBook | None = None

    def update_orderbook(self, ob: OrderBook) -> None:
        self._last_ob = ob

    def compute(
        self,
        candles: list[BTCCandle],
        candles_1m: list[BTCCandle] | None = None,
        last_price: float | None = None,
        slot_open: float | None = None,
        seconds_remaining: float | None = None,
        micro: dict | None = None,  # v3: btc_ret_15s_pct / yes_chg_15s / flow_imb_60s
    ) -> TechnicalFeatures | None:
        if len(candles) < 30:
            logger.debug(f"FeatureEngine: not enough candles ({len(candles)}/30)")
            return None

        closes = _closes(candles)
        vols = _volumes(candles)

        rsi = calc_rsi(closes)
        macd, macd_sig, macd_hist = calc_macd(closes)
        vwap = calc_vwap(candles[-20:])
        price = closes[-1]
        price_vs_vwap = (price - vwap) / vwap * 100 if vwap > 0 else 0.0
        avg_vol = np.mean(vols[-20:]) if len(vols) >= 20 else np.mean(vols)
        vol_ratio = float(vols[-1] / avg_vol) if avg_vol > 0 else 1.0
        bb_pos = calc_bollinger(closes)
        atr_pct = calc_atr_pct(candles)
        ob_imbalance = self._last_ob.imbalance if self._last_ob else 0.0

        closes_1m = _closes(candles_1m) if candles_1m else None
        slot_feats = calc_slot_momentum_features(
            closes_1m, last_price or float(price), slot_open, seconds_remaining,
        )

        # v4 multiframe: classic indicators at the 1-minute frame — the
        # horizon that actually matches a 5-minute bet (RSI-14 here spans
        # 14 min vs 70 min on the 5m frame). Neutral defaults during warmup.
        mf = {"rsi_14_1m": 50.0, "macd_hist_1m": 0.0, "bb_position_1m": 0.5}
        if closes_1m is not None and len(closes_1m) >= 35:
            mf["rsi_14_1m"] = calc_rsi(closes_1m)
            mf["macd_hist_1m"] = calc_macd(closes_1m)[2]
            mf["bb_position_1m"] = calc_bollinger(closes_1m)

        return TechnicalFeatures(
            timestamp=datetime.now(tz=timezone.utc),
            rsi_14=rsi,
            macd=macd,
            macd_signal=macd_sig,
            macd_hist=macd_hist,
            vwap=vwap,
            price_vs_vwap_pct=price_vs_vwap,
            volume_ratio=vol_ratio,
            bb_position=bb_pos,
            atr_pct=atr_pct,
            ob_imbalance=ob_imbalance,
            candles=candles[-50:],
            **slot_feats,
            **mf,
            **(micro or {}),
        )
