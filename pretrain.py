"""
Historical pretraining dataset generator + initial trainer.

    python pretrain.py                # 180 days of 1m data -> pretrain.jsonl -> train
    python pretrain.py --days 365
    python pretrain.py --skip-download   # regenerate/train from cached candles

Why this exists: live Polymarket slots produce at most 288 labeled slots/day —
far too slow to train anything trustworthy. But the label ("did BTC close the
5m window above its open") is computable from FREE Binance history, and every
v2 feature except order-book imbalance is too. This generates hundreds of
thousands of training rows in minutes, which the live rows then re-anchor
(they carry 5x weight in training — see src/training_pipeline.py).

Notes on fidelity:
- ob_imbalance is set to 0 (unknown historically) — the model learns to treat
  it as a mild live-only refinement.
- yes_price per row is SYNTHETIC: a logistic of the slot's current move vs
  recent volatility, mimicking an efficient market. It only affects the
  simulated-PnL validation gate, conservatively: the model gets credit only
  for what an efficient market wouldn't already price in.
"""
import argparse
import json
import math
import sys
import time
from collections import namedtuple
from pathlib import Path

import httpx
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))

from src.engine.features import calc_rsi, calc_macd, calc_vwap, calc_bollinger, calc_atr_pct
from src.engine.vector import FEATURE_KEYS  # noqa: F401 (docs/consistency)

ROOT = Path(__file__).parent
RAW_FILE = ROOT / "data" / "pretrain_klines_1m.json"
OUT_FILE = ROOT / "data" / "pretrain.jsonl"

REST_HOSTS = [
    "https://data-api.binance.vision",
    "https://api.binance.com",
]

# Lightweight candle for the indicator functions (they only read these attrs)
C = namedtuple("C", ["open", "high", "low", "close", "volume"])

# Sample decision points inside each 5m slot (seconds since slot start) —
# mirrors the live cadence where evaluations happen throughout the slot but
# execution is blocked in the final 90s (min_execution_seconds).
SAMPLE_OFFSETS = [45, 105, 165, 205]


def download_klines(days: int) -> list[list]:
    end_ms = int(time.time() // 300 * 300 * 1000)
    start_ms = end_ms - days * 86400 * 1000
    out: list[list] = []
    cursor = start_ms
    total_est = days * 1440
    with httpx.Client(timeout=20) as client:
        while cursor < end_ms:
            batch = None
            for host in REST_HOSTS:
                try:
                    r = client.get(f"{host}/api/v3/klines", params={
                        "symbol": "BTCUSDT", "interval": "1m",
                        "startTime": cursor, "limit": 1000,
                    })
                    r.raise_for_status()
                    batch = r.json()
                    break
                except Exception:
                    continue
            if not batch:
                print(f"  [warn] fetch failed at cursor {cursor}, retrying in 3s...")
                time.sleep(3)
                continue
            out.extend(batch)
            cursor = batch[-1][0] + 60_000
            if len(out) % 20000 < 1000:
                print(f"  {len(out):,}/{total_est:,} velas 1m descargadas...")
            time.sleep(0.12)  # courtesy rate limit
    print(f"  descarga completa: {len(out):,} velas 1m")
    return out


def build_5m(klines_1m: list[list]) -> dict[int, C]:
    """Aggregate 1m klines into 5m candles keyed by slot-start epoch (s)."""
    slots: dict[int, list[list]] = {}
    for k in klines_1m:
        slot = (k[0] // 1000) // 300 * 300
        slots.setdefault(slot, []).append(k)
    out = {}
    for slot, ks in slots.items():
        if len(ks) != 5:
            continue  # incomplete slot (edges of the range)
        ks.sort(key=lambda x: x[0])
        out[slot] = C(
            open=float(ks[0][1]),
            high=max(float(x[2]) for x in ks),
            low=min(float(x[3]) for x in ks),
            close=float(ks[-1][4]),
            volume=sum(float(x[5]) for x in ks),
        )
    return out


def generate_rows(klines_1m: list[list]) -> int:
    by_minute = {(k[0] // 1000): k for k in klines_1m}
    candles_5m = build_5m(klines_1m)
    slot_keys = sorted(candles_5m.keys())
    print(f"  {len(slot_keys):,} slots 5m completos")

    OUT_FILE.parent.mkdir(exist_ok=True)
    written = 0
    with OUT_FILE.open("w", encoding="utf-8") as f:
        for idx in range(60, len(slot_keys)):
            slot = slot_keys[idx]
            # Continuity check: need an unbroken trailing window of 5m slots
            if slot_keys[idx - 60] != slot - 60 * 300:
                continue
            hist_5m = [candles_5m[slot_keys[j]] for j in range(idx - 60, idx)]
            closes_5m = np.array([c.close for c in hist_5m])
            vols_5m = np.array([c.volume for c in hist_5m])

            # Indicators as of slot start (last CLOSED 5m candle = previous slot,
            # exactly like live where the buffer only holds closed candles)
            rsi = calc_rsi(closes_5m)
            macd, macd_sig, macd_hist = calc_macd(closes_5m)
            vwap = calc_vwap(hist_5m[-20:])
            avg_vol = float(np.mean(vols_5m[-20:]))
            vol_ratio = float(vols_5m[-1] / avg_vol) if avg_vol > 0 else 1.0
            bb_pos = calc_bollinger(closes_5m)
            atr_pct = calc_atr_pct(hist_5m)

            # Slot open/close from the slot's own 1m minutes
            k0 = by_minute.get(slot)
            k4 = by_minute.get(slot + 240)
            if not k0 or not k4:
                continue
            slot_open = float(k0[1])
            slot_close = float(k4[4])
            label_up = slot_close >= slot_open

            for offset in SAMPLE_OFFSETS:
                minute_idx = offset // 60
                km = by_minute.get(slot + minute_idx * 60)
                if not km:
                    continue
                last_price = float(km[4])

                # 1m closes strictly before the sample point — 40 minutes for
                # the v4 multiframe indicators, tail reused for momentum
                closes_1m = []
                for back in range(40, 0, -1):
                    kb = by_minute.get(slot + (minute_idx - back) * 60)
                    if kb:
                        closes_1m.append(float(kb[4]))
                mom_1m = ((last_price - closes_1m[-1]) / closes_1m[-1] * 100) if len(closes_1m) >= 1 and closes_1m[-1] > 0 else 0.0
                mom_3m = ((last_price - closes_1m[-3]) / closes_1m[-3] * 100) if len(closes_1m) >= 3 and closes_1m[-3] > 0 else 0.0
                rvol = 0.0
                if len(closes_1m) >= 6:
                    arr6 = np.array(closes_1m[-6:])
                    rets = np.diff(arr6) / arr6[:-1] * 100
                    rvol = float(np.std(rets))
                # v4 multiframe: classic indicators on the 1m frame
                rsi_1m, macdh_1m, bb_1m = 50.0, 0.0, 0.5
                if len(closes_1m) >= 35:
                    arr1m = np.array(closes_1m)
                    rsi_1m = calc_rsi(arr1m)
                    macdh_1m = calc_macd(arr1m)[2]
                    bb_1m = calc_bollinger(arr1m)

                slot_move_pct = (last_price - slot_open) / slot_open * 100
                secs_remaining = 300 - offset
                price = last_price
                price_vs_vwap = (price - vwap) / vwap * 100 if vwap > 0 else 0.0

                # Synthetic efficient-market yes_price (see module docstring)
                z = slot_move_pct / (rvol + 0.05)
                pseudo_yes = min(0.95, max(0.05, 0.5 + 0.35 * math.tanh(z)))

                row = {
                    "ts": slot + offset,
                    "features": {
                        "rsi_14": rsi, "macd": macd, "macd_signal": macd_sig,
                        "macd_hist": macd_hist, "price_vs_vwap_pct": price_vs_vwap,
                        "volume_ratio": vol_ratio, "bb_position": bb_pos,
                        "atr_pct": atr_pct, "ob_imbalance": 0.0,
                        "slot_move_pct": slot_move_pct,
                        "secs_remaining_norm": secs_remaining / 300.0,
                        "mom_1m_pct": mom_1m, "mom_3m_pct": mom_3m,
                        "rvol_5m_pct": rvol,
                        "rsi_14_1m": rsi_1m, "macd_hist_1m": macdh_1m,
                        "bb_position_1m": bb_1m,
                    },
                    "market": {"yes_price": round(pseudo_yes, 3), "no_price": round(1 - pseudo_yes, 3)},
                    "label_up": label_up,
                    "btc_open": slot_open, "btc_close": slot_close,
                    "source": "binance_hist",
                }
                f.write(json.dumps(row) + "\n")
                written += 1

            if idx % 5000 == 0:
                print(f"  {written:,} filas generadas...")
    return written


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=180)
    parser.add_argument("--skip-download", action="store_true")
    args = parser.parse_args()

    if args.skip_download and RAW_FILE.exists():
        print("[1/3] Usando velas cacheadas...")
        klines = json.loads(RAW_FILE.read_text(encoding="utf-8"))
    else:
        print(f"[1/3] Descargando {args.days} dias de velas 1m de Binance...")
        klines = download_klines(args.days)
        RAW_FILE.parent.mkdir(exist_ok=True)
        RAW_FILE.write_text(json.dumps(klines), encoding="utf-8")

    print("[2/3] Generando dataset de entrenamiento...")
    n = generate_rows(klines)
    print(f"  {n:,} filas -> {OUT_FILE}")

    print("[3/3] Entrenando y validando (multi-fold + PnL simulado)...")
    from src.training_pipeline import train_and_maybe_save
    summary = train_and_maybe_save()

    if summary.get("folds"):
        print(f"\n{'Fold':<6}{'N':<8}{'Acc':<9}{'Base':<9}{'simPnL':<10}{'Trades':<8}")
        for r in summary["folds"]:
            print(f"{r['fold']:<6}{r['n']:<8}{r['acc']:<9.1%}{r['baseline']:<9.1%}"
                  f"{r['sim_pnl']:<10.2f}{r['sim_trades']:<8}")
        print(f"\nAcc promedio    : {summary['avg_acc']:.1%} (baseline {summary['avg_baseline']:.1%})")
        print(f"Folds ganadores : {summary['folds_beating_baseline']}")
        print(f"PnL simulado    : {summary['sim_pnl_total']:+.2f} en {summary['sim_trades_total']} trades")

    if summary["saved"]:
        print(f"\nMODELO DESPLEGADO -> {summary['model_file']}")
        print("El bot lo carga en caliente en el proximo ciclo de auto-retrain, o al reiniciar.")
    else:
        print(f"\nNO desplegado: {summary.get('reason')}")
        sys.exit(1)


if __name__ == "__main__":
    main()
