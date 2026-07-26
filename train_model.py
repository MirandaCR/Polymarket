"""
Manual CLI for (re)training the XGBoost direction model.

    python train_model.py
    python train_model.py --min-rows 500 --folds 8

NOTE: the bot also retrains AUTOMATICALLY in the background (see
src/orchestrator.py::_auto_retrain_loop) once enough new labeled rows
accumulate — running this by hand is optional, not required.

All logic lives in src/training_pipeline.py (shared with the auto-loop).
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from src.training_pipeline import train_and_maybe_save


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--min-rows", type=int, default=300)
    parser.add_argument("--folds", type=int, default=5)
    args = parser.parse_args()

    summary = train_and_maybe_save(min_rows=args.min_rows, folds=args.folds)

    print(f"Dataset: {summary['rows']} rows ({summary.get('live_rows', 0)} live + "
          f"{summary.get('pretrain_rows', 0)} historical)")
    if summary.get("folds"):
        print(f"\n{'Fold':<6}{'N':<8}{'Acc':<9}{'Base':<9}{'simPnL':<10}{'Trades':<8}")
        for r in summary["folds"]:
            print(f"{r['fold']:<6}{r['n']:<8}{r['acc']:<9.1%}{r['baseline']:<9.1%}"
                  f"{r['sim_pnl']:<10.2f}{r['sim_trades']:<8}")
        print(f"\nWeighted average accuracy : {summary['avg_acc']:.1%}")
        print(f"Weighted average baseline : {summary['avg_baseline']:.1%}")
        print(f"Folds beating baseline    : {summary['folds_beating_baseline']}")
        print(f"Simulated PnL             : {summary['sim_pnl_total']:+.2f} "
              f"({summary['sim_trades_total']} trades)")
        if summary.get("champion_acc") is not None:
            print(f"Deployed champion acc     : {summary['champion_acc']:.1%}")

    if summary["saved"]:
        print(f"\nSaved -> {summary['model_file']}")
        print("The running bot hot-reloads it automatically; otherwise next start.")
    else:
        print(f"\nNOT saved: {summary.get('reason', 'unknown')}")
        sys.exit(1)


if __name__ == "__main__":
    main()
