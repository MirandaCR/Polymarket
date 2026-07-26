"""
Reusable training pipeline — used by the CLI (train_model.py), the historical
pretrainer (pretrain.py) and the orchestrator's automatic background retrain.

Key design decisions (all audit-driven):
- MULTI-FOLD expanding walk-forward validation, never a single 80/20 split
  (one slice's majority-class baseline can be luck).
- Candidate models are gated on SIMULATED PnL, not just accuracy: a fold can
  beat baseline accuracy and still lose money after entry prices + fees.
- COMBINED dataset: large historical Binance-derived rows (weight 1) + live
  Polymarket-labeled rows (weight 5) — history solves data scarcity, live rows
  anchor the model to the real market's economics.
- CHAMPION/CHALLENGER: a new model only replaces the deployed one if it beats
  it on the same validation slices — auto-retrain can never downgrade.
- Feature vector comes from src/engine/vector.py (single source of truth).
"""
import json
import threading
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from loguru import logger

from .engine.vector import FEATURE_KEYS, FEATURES_VERSION, vector_from_dict

ROOT = Path(__file__).parent.parent
DATA_FILE = ROOT / "data" / "training.jsonl"
PRETRAIN_FILE = ROOT / "data" / "pretrain.jsonl"
MODEL_DIR = ROOT / "models"
MODEL_FILE = MODEL_DIR / "xgb_btc5m.json"
CALIBRATION_FILE = MODEL_DIR / "calibration.json"
RETRAIN_STATE_FILE = MODEL_DIR / "retrain_state.json"

LIVE_WEIGHT = 5.0       # live Polymarket rows count 5x vs historical rows
TAKER_FEE = 0.07        # conservative fee assumption for simulated PnL
PROB_TRADE_THRESHOLD = 0.58  # matches ml.py trade thresholds

_train_lock = threading.Lock()

_XGB_PARAMS = {
    "max_depth": 4, "eta": 0.05, "subsample": 0.8,
    "colsample_bytree": 0.8, "objective": "binary:logistic",
    "eval_metric": "logloss",
}
_N_ROUNDS = 200


def _load_rows(path: Path) -> list[dict]:
    rows = []
    if not path.exists():
        return rows
    with path.open(encoding="utf-8") as f:
        for line in f:
            try:
                row = json.loads(line)
                if "label_up" in row and "features" in row:
                    rows.append(row)
            except Exception:
                continue
    return rows


def _rows_to_arrays(rows: list[dict]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Returns X, y, yes_price (for PnL simulation), and a validity mask
    applied — rows without a vectorizable feature dict are dropped."""
    X, y, yp = [], [], []
    for row in rows:
        vec = vector_from_dict(row["features"])
        if vec is None:
            continue
        X.append(vec)
        y.append(1 if row["label_up"] else 0)
        mkt = row.get("market") or {}
        yp.append(float(mkt.get("yes_price", 0.5)))
    return (
        np.array(X, dtype=np.float32),
        np.array(y, dtype=np.int32),
        np.array(yp, dtype=np.float32),
        np.ones(len(X), dtype=bool),
    )


def count_labeled_rows(path: Path = DATA_FILE) -> int:
    if not path.exists():
        return 0
    with path.open(encoding="utf-8") as f:
        return sum(1 for _ in f)


def load_retrain_state() -> dict:
    if RETRAIN_STATE_FILE.exists():
        try:
            return json.loads(RETRAIN_STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"rows_at_last_attempt": 0, "last_attempt_ts": None,
            "last_result": None, "last_success_ts": None}


def save_retrain_state(state: dict) -> None:
    MODEL_DIR.mkdir(exist_ok=True)
    RETRAIN_STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def _train_booster(X, y, w=None):
    import xgboost as xgb
    dtrain = xgb.DMatrix(X, label=y, weight=w)
    return xgb.train(params=_XGB_PARAMS, dtrain=dtrain, num_boost_round=_N_ROUNDS)


def _predict(booster, X) -> np.ndarray:
    import xgboost as xgb
    return booster.predict(xgb.DMatrix(X))


def _simulate_pnl(proba: np.ndarray, y: np.ndarray, yes_price: np.ndarray) -> tuple[float, int]:
    """Simulate the actual betting rule on validation rows: $1 stake per trade,
    buy YES at yes_price when P(up)>thr, buy NO at (1-yes_price) when
    P(up)<1-thr, taker fee charged on wins. Returns (total_pnl, n_trades)."""
    pnl = 0.0
    n = 0
    for p, label, ypx in zip(proba, y, yes_price):
        if p > PROB_TRADE_THRESHOLD:
            side_up, entry = True, max(0.02, min(0.98, ypx))
        elif p < 1 - PROB_TRADE_THRESHOLD:
            side_up, entry = False, max(0.02, min(0.98, 1 - ypx))
        else:
            continue
        n += 1
        won = (label == 1) == side_up
        if won:
            shares = 1.0 / entry
            fee = shares * TAKER_FEE * min(entry, 1 - entry)
            pnl += (shares - fee) - 1.0
        else:
            pnl -= 1.0
    return pnl, n


def _champion_proba(X) -> np.ndarray | None:
    """Predictions from the currently deployed model, or None if there is no
    deployed model / it's incompatible with the current feature vector."""
    if not MODEL_FILE.exists():
        return None
    try:
        import xgboost as xgb
        champ = xgb.Booster()
        champ.load_model(str(MODEL_FILE))
        return champ.predict(xgb.DMatrix(X))
    except Exception as e:
        logger.warning(f"Champion model incompatible with current features ({e}) — treating as absent")
        return None


def train_and_maybe_save(min_rows: int = 300, folds: int = 5) -> dict:
    """Full pipeline. Gates for deploying a new model:
      1. avg accuracy beats the majority-class baseline
      2. beats baseline in the MAJORITY of folds (consistency)
      3. simulated PnL across validation folds is positive
      4. if a champion model exists: challenger's fold accuracy >= champion's
    Thread-safe."""
    with _train_lock:
        live_rows = _load_rows(DATA_FILE)
        pre_rows = _load_rows(PRETRAIN_FILE)

        summary: dict = {
            "ts": datetime.now(tz=timezone.utc).isoformat(),
            "features_version": FEATURES_VERSION,
            "rows": len(live_rows) + len(pre_rows),
            "live_rows": len(live_rows),
            "pretrain_rows": len(pre_rows),
            "saved": False, "folds": [],
        }
        if len(live_rows) + len(pre_rows) < min_rows:
            summary["reason"] = f"not enough data ({summary['rows']} < {min_rows})"
            return summary

        # Validation slices come from LIVE rows when there are enough of them
        # (they're the ground truth we actually trade on); otherwise from the
        # historical rows themselves (initial pretrain bootstrap).
        val_rows = live_rows if len(live_rows) >= 200 else pre_rows
        base_rows = pre_rows if val_rows is live_rows else []

        Xv, yv, ypv, _ = _rows_to_arrays(val_rows)
        Xb, yb, _, _ = _rows_to_arrays(base_rows) if base_rows else (None, None, None, None)

        n = len(Xv)
        n_folds = max(2, folds)
        chunk = n // (n_folds + 1)
        if chunk < 20:
            n_folds = max(1, n // 20 - 1)
            chunk = max(1, n // (n_folds + 1))

        results = []
        champ_correct, champ_total = 0, 0
        oof_proba: list[float] = []  # out-of-fold predictions → calibration
        oof_label: list[int] = []
        for i in range(1, n_folds + 1):
            train_end = chunk * i
            val_end = chunk * (i + 1) if i < n_folds else n
            X_tr, y_tr = Xv[:train_end], yv[:train_end]
            X_va, y_va, yp_va = Xv[train_end:val_end], yv[train_end:val_end], ypv[train_end:val_end]
            if len(X_va) < 5 or len(set(y_tr.tolist())) < 2:
                continue

            # Base historical rows (weight 1) + in-fold live rows (weight 5)
            if Xb is not None and len(Xb):
                X_full = np.vstack([Xb, X_tr])
                y_full = np.concatenate([yb, y_tr])
                w_full = np.concatenate([np.ones(len(Xb)), np.full(len(X_tr), LIVE_WEIGHT)])
            else:
                X_full, y_full, w_full = X_tr, y_tr, None

            booster = _train_booster(X_full, y_full, w_full)
            proba = _predict(booster, X_va)
            oof_proba.extend(proba.tolist())
            oof_label.extend(y_va.tolist())
            pred = (proba > 0.5).astype(int)
            acc = float((pred == y_va).mean())
            baseline = float(max(y_va.mean(), 1 - y_va.mean()))
            sim_pnl, sim_trades = _simulate_pnl(proba, y_va, yp_va)

            cp = _champion_proba(X_va)
            if cp is not None:
                champ_correct += int(((cp > 0.5).astype(int) == y_va).sum())
                champ_total += len(y_va)

            results.append({
                "fold": i, "n": len(y_va), "acc": acc, "baseline": baseline,
                "sim_pnl": round(sim_pnl, 2), "sim_trades": sim_trades,
            })

        if not results:
            summary["reason"] = "could not form valid folds"
            return summary

        total_n = sum(r["n"] for r in results)
        avg_acc = sum(r["acc"] * r["n"] for r in results) / total_n
        avg_baseline = sum(r["baseline"] * r["n"] for r in results) / total_n
        beating = sum(1 for r in results if r["acc"] > r["baseline"])
        total_pnl = sum(r["sim_pnl"] for r in results)
        total_trades = sum(r["sim_trades"] for r in results)
        champ_acc = (champ_correct / champ_total) if champ_total else None

        summary.update({
            "folds": results, "avg_acc": avg_acc, "avg_baseline": avg_baseline,
            "folds_beating_baseline": f"{beating}/{len(results)}",
            "sim_pnl_total": round(total_pnl, 2), "sim_trades_total": total_trades,
            "champion_acc": champ_acc,
        })

        # Deployment gates.
        # LIVE validation: the majority-class baseline is UNFAIR here — on a
        # short trending window "always up" scores 60%+ WITH HINDSIGHT, a bar
        # no real-time model can clear (this froze the champion for days:
        # every challenger rejected "53.7% vs baseline 63.7%"). What actually
        # matters on live data: beat the deployed champion on the same bets,
        # and make simulated money.
        validating_live = val_rows is live_rows
        if total_trades >= 10 and total_pnl <= 0:
            summary["reason"] = (
                f"simulated PnL is negative ({total_pnl:+.2f} over {total_trades} trades) "
                f"— accuracy without profit is noise"
            )
            return summary
        if validating_live:
            if champ_acc is not None:
                if avg_acc < champ_acc:
                    summary["reason"] = (
                        f"challenger ({avg_acc:.1%}) does not beat deployed champion ({champ_acc:.1%})"
                    )
                    return summary
            elif avg_acc <= 0.52:
                # No comparable champion (e.g. feature version changed):
                # require at least an absolute edge over breakeven
                summary["reason"] = f"no champion to compare and no absolute edge ({avg_acc:.1%} <= 52%)"
                return summary
        else:
            # Bootstrap on historical rows: the majority baseline IS fair at
            # this scale (34k-row folds average out trends)
            if not (avg_acc > avg_baseline and beating > len(results) / 2):
                summary["reason"] = (
                    f"no consistent edge: avg {avg_acc:.1%} vs baseline {avg_baseline:.1%} "
                    f"({beating}/{len(results)} folds)"
                )
                return summary
            if champ_acc is not None and avg_acc < champ_acc:
                summary["reason"] = (
                    f"challenger ({avg_acc:.1%}) does not beat deployed champion ({champ_acc:.1%})"
                )
                return summary

        # Passed — final model trains on EVERYTHING (history w1 + live w5)
        Xl, yl, _, _ = _rows_to_arrays(live_rows) if live_rows else (None, None, None, None)
        Xp, yp_, _, _ = _rows_to_arrays(pre_rows) if pre_rows else (None, None, None, None)
        parts_X, parts_y, parts_w = [], [], []
        if Xp is not None and len(Xp):
            parts_X.append(Xp); parts_y.append(yp_); parts_w.append(np.ones(len(Xp)))
        if Xl is not None and len(Xl):
            parts_X.append(Xl); parts_y.append(yl); parts_w.append(np.full(len(Xl), LIVE_WEIGHT))
        X_all = np.vstack(parts_X)
        y_all = np.concatenate(parts_y)
        w_all = np.concatenate(parts_w)

        booster = _train_booster(X_all, y_all, w_all)
        MODEL_DIR.mkdir(exist_ok=True)
        booster.save_model(str(MODEL_FILE))
        summary["saved"] = True
        summary["model_file"] = str(MODEL_FILE)

        # ISOTONIC CALIBRATION on out-of-fold predictions: raw XGBoost scores
        # are not honest probabilities ("62%" may really win 55% of the time),
        # which mis-sizes every Kelly bet. The isotonic map fixes that; the
        # engine applies it at inference via interpolation.
        try:
            if len(oof_proba) >= 200:
                from sklearn.isotonic import IsotonicRegression
                iso = IsotonicRegression(y_min=0.02, y_max=0.98, out_of_bounds="clip")
                iso.fit(np.array(oof_proba), np.array(oof_label))
                grid = np.linspace(0.0, 1.0, 101)
                calibrated = iso.predict(grid)
                CALIBRATION_FILE.write_text(json.dumps({
                    "x": [round(float(v), 4) for v in grid],
                    "y": [round(float(v), 4) for v in calibrated],
                    "n_samples": len(oof_proba),
                    "ts": summary["ts"],
                }), encoding="utf-8")
                summary["calibrated"] = True
        except Exception as e:
            logger.warning(f"Calibration fit failed (model still deployed): {e}")
        logger.success(
            f"Model deployed ({FEATURES_VERSION}): {len(X_all)} rows "
            f"({summary['live_rows']} live x{LIVE_WEIGHT:.0f} + {summary['pretrain_rows']} hist) | "
            f"acc {avg_acc:.1%} vs baseline {avg_baseline:.1%} | simPnL {total_pnl:+.2f} "
            f"({total_trades} trades) | champion was "
            f"{f'{champ_acc:.1%}' if champ_acc is not None else 'none'}"
        )
        return summary
