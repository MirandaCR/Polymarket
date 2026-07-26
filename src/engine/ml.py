from datetime import datetime, timezone
from typing import Literal
import numpy as np
from loguru import logger
from ..config import settings
from ..models import TechnicalFeatures, MLSignal
from .vector import vector_from_dict


def _features_to_vector(f: TechnicalFeatures) -> np.ndarray:
    # Canonical v2 vector — single definition shared with training and the
    # historical generator (src/engine/vector.py). Never inline this again.
    vec = vector_from_dict(f.model_dump(exclude={"candles"}))
    return np.array(vec, dtype=np.float32)


class MLSignalEngine:
    """
    Production: loads a trained XGBoost model.
    Startup / no model file: falls back to a rule-based heuristic
    that mimics what the model would learn, so the system is always runnable.
    """

    def __init__(self) -> None:
        self._model = None
        self._model_version = "heuristic_v0"
        self._try_load_model()

    def reload(self) -> bool:
        """Hot-swap the model after a background retrain — no restart needed.
        Returns True if a trained model is active after the reload."""
        self._try_load_model()
        return self._model is not None

    def _try_load_model(self) -> None:
        try:
            import xgboost as xgb
            import os
            model_path = "models/xgb_btc5m.json"
            if os.path.exists(model_path):
                # Load via the raw Booster, not XGBClassifier — the sklearn
                # wrapper's save/load path is broken on some xgboost/scikit-learn
                # version combos (a `_estimator_type` AttributeError observed
                # with xgboost 3.0 + scikit-learn 1.9). The Booster API is
                # version-stable and is what train_model.py now saves with.
                self._model = xgb.Booster()
                self._model.load_model(model_path)
                self._model_version = "xgb_v1"
                logger.success(f"ML model loaded from {model_path}")
            else:
                logger.info("No trained ML model found — using heuristic fallback")
        except Exception as e:
            logger.warning(f"ML model load failed: {e} — using heuristic")
        # Isotonic calibration curve (optional): maps raw scores to HONEST
        # probabilities so Kelly sizes bets on numbers that mean what they say
        self._calibration: tuple[list[float], list[float]] | None = None
        try:
            import json as _json
            import os
            if os.path.exists("models/calibration.json"):
                cal = _json.loads(open("models/calibration.json", encoding="utf-8").read())
                self._calibration = (cal["x"], cal["y"])
                logger.info(f"Calibration curve loaded ({cal.get('n_samples')} muestras OOF)")
        except Exception as e:
            logger.debug(f"Calibration load failed: {e}")

    def _calibrate(self, p: float) -> float:
        if not self._calibration:
            return p
        import numpy as _np
        return float(_np.interp(p, self._calibration[0], self._calibration[1]))

    def predict(self, features: TechnicalFeatures) -> MLSignal:
        if self._model is not None:
            return self._predict_xgb(features)
        return self._predict_heuristic(features)

    def _predict_xgb(self, f: TechnicalFeatures) -> MLSignal:
        try:
            import xgboost as xgb
            vec = _features_to_vector(f).reshape(1, -1)
            # Booster.predict with a binary:logistic objective returns P(class=1)
            # directly (a 1-element array here), unlike XGBClassifier's 2-column
            # predict_proba.
            up_prob = self._calibrate(float(self._model.predict(xgb.DMatrix(vec))[0]))
            if up_prob > 0.58:
                direction: Literal["UP", "DOWN", "SKIP"] = "UP"
                prob = up_prob
            elif up_prob < 0.42:
                direction = "DOWN"
                prob = 1 - up_prob
            else:
                direction = "SKIP"
                prob = 0.5

            return MLSignal(
                timestamp=datetime.now(tz=timezone.utc),
                direction=direction,
                probability=prob,
                model_version=self._model_version,
                top_features=["rsi_14", "macd_hist", "ob_imbalance"],
            )
        except Exception as e:
            logger.warning(f"XGB predict error: {e} — falling back to heuristic")
            return self._predict_heuristic(f)

    def _predict_heuristic(self, f: TechnicalFeatures) -> MLSignal:
        score = 0.0
        signals_used = []

        # RSI
        if f.rsi_14 < 35:
            score += 0.3
            signals_used.append("rsi_oversold")
        elif f.rsi_14 > 65:
            score -= 0.3
            signals_used.append("rsi_overbought")

        # MACD
        if f.macd_bullish:
            score += 0.25
            signals_used.append("macd_bull")
        elif f.macd_hist < 0 and f.macd < f.macd_signal:
            score -= 0.25
            signals_used.append("macd_bear")

        # Order book
        if f.ob_imbalance > 0.2:
            score += 0.2
            signals_used.append("ob_bid_heavy")
        elif f.ob_imbalance < -0.2:
            score -= 0.2
            signals_used.append("ob_ask_heavy")

        # Volume
        if f.volume_ratio > 1.5:
            score += 0.1 * (1 if score > 0 else -1)
            signals_used.append("high_volume")

        # Price vs VWAP
        if f.price_vs_vwap_pct > 0.3:
            score += 0.15
            signals_used.append("above_vwap")
        elif f.price_vs_vwap_pct < -0.3:
            score -= 0.15
            signals_used.append("below_vwap")

        # Map score to direction — threshold is configurable (ML_HEURISTIC_THRESHOLD)
        # since this heuristic is a stand-in until a trained model exists
        abs_score = abs(score)
        prob = 0.5 + abs_score * 0.35
        prob = min(0.85, max(0.5, prob))

        threshold = settings.ml_heuristic_threshold
        if score > threshold:
            direction: Literal["UP", "DOWN", "SKIP"] = "UP"
        elif score < -threshold:
            direction = "DOWN"
        else:
            direction = "SKIP"
            prob = 0.5

        return MLSignal(
            timestamp=datetime.now(tz=timezone.utc),
            direction=direction,
            probability=prob,
            model_version=self._model_version,
            top_features=signals_used[:3],
        )
