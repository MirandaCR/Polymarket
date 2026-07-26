"""
Lightweight append-only JSON persistence.
Survives restarts without a full database.
Data files go to ./data/ (auto-created).
"""
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from loguru import logger

_DATA_DIR = Path(__file__).parent.parent / "data"
_DATA_DIR.mkdir(exist_ok=True)

_TRADES_FILE = _DATA_DIR / "trades.jsonl"
_BANKROLL_FILE = _DATA_DIR / "bankroll.jsonl"
_RESOLUTIONS_FILE = _DATA_DIR / "resolutions.jsonl"

_lock = threading.Lock()


def _append(path: Path, record: dict) -> None:
    record.setdefault("saved_at", datetime.now(tz=timezone.utc).isoformat())
    with _lock:
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")


def save_trade(trade: dict) -> None:
    try:
        _append(_TRADES_FILE, trade)
    except Exception as e:
        logger.debug(f"Persistence: failed to save trade: {e}")


def save_bankroll_snapshot(snapshot: dict) -> None:
    try:
        _append(_BANKROLL_FILE, snapshot)
    except Exception as e:
        logger.debug(f"Persistence: failed to save bankroll snapshot: {e}")


def save_resolution(entry: dict) -> None:
    try:
        _append(_RESOLUTIONS_FILE, entry)
    except Exception as e:
        logger.debug(f"Persistence: failed to save resolution: {e}")


def load_recent_trades(n: int = 50) -> list[dict]:
    """Load last N trades from disk."""
    return _load_last_n(_TRADES_FILE, n)


def load_bankroll_history(n: int = 500) -> list[dict]:
    """Load last N bankroll snapshots from disk."""
    return _load_last_n(_BANKROLL_FILE, n)


def load_recent_resolutions(n: int = 50) -> list[dict]:
    """Load last N trade resolutions from disk."""
    return _load_last_n(_RESOLUTIONS_FILE, n)


def _load_last_n(path: Path, n: int) -> list[dict]:
    if not path.exists():
        return []
    lines: list[str] = []
    try:
        with path.open("r", encoding="utf-8") as f:
            lines = f.readlines()
    except Exception as e:
        logger.debug(f"Persistence: read error {path}: {e}")
        return []
    records = []
    for line in lines[-n:]:
        try:
            records.append(json.loads(line))
        except Exception:
            pass
    return records
