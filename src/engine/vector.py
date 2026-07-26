"""
Canonical feature vector — SINGLE source of truth shared by:
  - live inference (src/engine/ml.py)
  - training (src/training_pipeline.py)
  - historical dataset generation (pretrain.py)

If these ever diverge, the model silently reads garbage. Change the vector
ONLY here and bump FEATURES_VERSION so stale models are detected.

v2 adds slot-state and short-horizon momentum features — an audit found the
most predictive information for a 5-minute binary (how far price has already
moved from the slot open, and how much time is left) was logged but never fed
to the model, which only saw 5m-candle indicators spanning ~70 minutes.
"""
FEATURES_VERSION = "v5"

# Order matters — must match between training and inference.
FEATURE_KEYS = [
    # -- classic 5m-candle indicators (v1) --
    "rsi_14", "macd", "macd_signal", "macd_hist", "price_vs_vwap_pct",
    "volume_ratio", "bb_position", "atr_pct", "ob_imbalance",
    # -- slot state + short momentum (v2) --
    "slot_move_pct",        # (last price - slot open) / slot open * 100
    "secs_remaining_norm",  # seconds remaining in slot / 300
    "mom_1m_pct",           # pct change over the last 1 minute
    "mom_3m_pct",           # pct change over the last 3 minutes
    "rvol_5m_pct",          # realized vol: std of last five 1m returns (pct)
    # -- live-market microstructure (v3) — 0.0 in historical rows, so these
    #    tree splits are learned from live rows only (which carry 5x weight) --
    "btc_ret_15s_pct",      # BTC move over the last ~15s
    "yes_chg_15s",          # Polymarket YES price change over the last ~15s
    "flow_imb_60s",         # taker buy-sell imbalance on Binance, last 60s [-1,1]
    # -- 1-minute frame indicators (v4, "multiframe") — the classic signals
    #    recomputed at the horizon that actually matters for a 5-min bet:
    #    RSI-14 on 1m looks back 14 min (vs 70 min on the 5m frame).
    #    Fully computable in historical pretraining → millions of examples.
    "rsi_14_1m",            # RSI-14 over 1m closes (14-min lookback)
    "macd_hist_1m",         # MACD histogram over 1m closes (~26-min lookback)
    "bb_position_1m",       # position inside 20×1m Bollinger bands [0,1]
    # -- Polymarket ORDER BOOK (v5) — seeing the other side of the table:
    #    depth imbalance says where the walls of real money sit; spread says
    #    how alive/tradeable the market is. Live-only (0/defaults in history).
    "pm_book_imb",          # size-weighted bid-vs-ask imbalance, YES book [-1,1]
    "pm_spread",            # YES best ask - best bid (in price units, e.g. 0.01)
]


def vector_from_dict(feat: dict) -> list[float] | None:
    """Normalize a features dict (from TechnicalFeatures.model_dump(), a
    training.jsonl row, or the historical generator) into the model vector.
    Missing v2 keys default to 0.0 so old rows stay loadable."""
    try:
        return [
            feat["rsi_14"] / 100,
            feat["macd"] / 1000,
            feat["macd_signal"] / 1000,
            feat["macd_hist"] / 1000,
            feat["price_vs_vwap_pct"] / 10,
            min(feat["volume_ratio"], 5) / 5,
            feat["bb_position"],
            feat["atr_pct"] / 5,
            feat["ob_imbalance"],
            float(feat.get("slot_move_pct", 0.0)) / 0.5,   # ±0.5% typical 5m range
            float(feat.get("secs_remaining_norm", 0.0)),
            float(feat.get("mom_1m_pct", 0.0)) / 0.3,
            float(feat.get("mom_3m_pct", 0.0)) / 0.6,
            float(feat.get("rvol_5m_pct", 0.0)) / 0.2,
            float(feat.get("btc_ret_15s_pct", 0.0)) / 0.08,  # ±0.08% typical 15s move
            float(feat.get("yes_chg_15s", 0.0)) / 0.04,      # ±4c typical odds move
            float(feat.get("flow_imb_60s", 0.0)),            # already in [-1, 1]
            float(feat.get("rsi_14_1m", 50.0)) / 100,        # neutral default 0.5
            float(feat.get("macd_hist_1m", 0.0)) / 20,       # 1m-frame hist is small
            float(feat.get("bb_position_1m", 0.5)),          # neutral default mid-band
            float(feat.get("pm_book_imb", 0.0)),             # already in [-1, 1]
            float(feat.get("pm_spread", 0.01)) / 0.02,       # 1c spread → 0.5
        ]
    except (KeyError, TypeError):
        return None
