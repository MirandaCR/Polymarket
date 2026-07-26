"""
Training-data collector.

Every pipeline evaluation is buffered per market slot; when the slot resolves
(official open/close known), each evaluation gets labeled with the actual
outcome and appended to data/training.jsonl. Feed that file to train_model.py
to train the XGBoost model that replaces the heuristic.

One line per labeled evaluation:
{
  "ts", "market_id", "seconds_remaining",
  "features": {rsi_14, macd, macd_signal, macd_hist, price_vs_vwap_pct,
               volume_ratio, bb_position, atr_pct, ob_imbalance},
  "market": {yes_price, no_price},
  "signals": {ml_dir, ml_prob, graph_score, v3_dir, v3_conf},
  "label_up": bool,        # did the slot resolve Up?
  "btc_open", "btc_close"
}
"""
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from loguru import logger

_DATA_DIR = Path(__file__).parent.parent / "data"
_DATA_DIR.mkdir(exist_ok=True)
_TRAINING_FILE = _DATA_DIR / "training.jsonl"

_lock = threading.Lock()


class TrainingCollector:
    def __init__(self) -> None:
        # Evaluations awaiting their outcome label, keyed BY MARKET. This must
        # be per-market: the next market becomes tradeable ~10s BEFORE the
        # previous slot closes, and resolution (which labels) runs as a delayed
        # task after the true close. A single shared buffer meant the new
        # slot's first evaluation wiped the old slot's rows moments before the
        # labeler arrived — data collection silently produced ZERO rows for
        # two days (found via audit).
        self._pending: dict[str, list[dict]] = {}

    def record_evaluation(
        self,
        market_id: str,
        seconds_remaining: float,
        features: dict,
        yes_price: float,
        no_price: float,
        ml_dir: str,
        ml_prob: float,
    ) -> None:
        from .engine.vector import FEATURE_KEYS
        self._pending.setdefault(market_id, []).append({
            "ts": datetime.now(tz=timezone.utc).isoformat(),
            "market_id": market_id,
            "seconds_remaining": seconds_remaining,
            # Persist exactly the canonical feature set (v2) — the trainer
            # vectorizes from these keys, so training/inference can't diverge
            "features": {k: features.get(k) for k in FEATURE_KEYS},
            "market": {"yes_price": yes_price, "no_price": no_price},
            "signals": {"ml_dir": ml_dir, "ml_prob": ml_prob},
        })
        # Prune: keep at most the 4 most recent market buffers. Older ones
        # were never labeled (missed resolution) — useless without outcomes.
        while len(self._pending) > 4:
            stale_id = next(iter(self._pending))
            dropped = self._pending.pop(stale_id)
            logger.debug(f"TrainingCollector: dropping {len(dropped)} unlabeled evals for {stale_id}")

    def label_and_flush(self, market_id: str, btc_open: float, btc_close: float) -> int:
        """Label the buffered evaluations for `market_id` with the real outcome
        and append them to training.jsonl. Returns rows written."""
        rows = self._pending.pop(market_id, [])
        if not rows:
            return 0
        label_up = btc_close >= btc_open  # Polymarket rule: ties resolve Up

        written = 0
        try:
            with _lock, _TRAINING_FILE.open("a", encoding="utf-8") as f:
                for row in rows:
                    row["label_up"] = label_up
                    row["btc_open"] = btc_open
                    row["btc_close"] = btc_close
                    f.write(json.dumps(row, default=str) + "\n")
                    written += 1
            logger.info(f"TrainingCollector: labeled {written} evals (up={label_up}) → training.jsonl")
        except Exception as e:
            logger.warning(f"TrainingCollector write failed: {e}")
        return written
