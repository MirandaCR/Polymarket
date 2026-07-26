import asyncio
import json
from datetime import datetime, timezone
from typing import Any
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger
from ..config import settings as _settings

app = FastAPI(title="TIDAL API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Global state — populated by the Orchestrator
_state: dict[str, Any] = {
    "session_stats": None,
    "last_signal": None,
    "last_trade": None,
    "current_market": None,
    "graph_data": None,
    "candle_buffer": [],
    "trade_history": [],
    "reasoning_feed": [],
    "system_status": "STARTING",
    "features": None,
    "eval_history": [],
    "pipeline_state": None,
    "market_history": [],
    "bankroll_history": [],          # [{ts, bankroll, pnl}] for P&L chart
    "trading_mode": _settings.trading_mode,  # "paper" | "live" — mutable at runtime
    "trade_resolutions": [],         # resolved paper trades with PnL
}

_clients: set[WebSocket] = set()


def update_state(key: str, value: Any) -> None:
    _state[key] = value


def push_trade(trade: dict) -> None:
    _state["trade_history"].insert(0, trade)
    _state["trade_history"] = _state["trade_history"][:100]


def push_reasoning(entry: dict) -> None:
    _state["reasoning_feed"].insert(0, entry)
    _state["reasoning_feed"] = _state["reasoning_feed"][:20]


def push_eval(entry: dict) -> None:
    _state["eval_history"].append(entry)
    _state["eval_history"] = _state["eval_history"][-100:]


def push_market_snapshot(snapshot: dict) -> None:
    _state["market_history"].append(snapshot)
    _state["market_history"] = _state["market_history"][-200:]


def push_bankroll_snapshot(snapshot: dict) -> None:
    _state["bankroll_history"].append(snapshot)
    _state["bankroll_history"] = _state["bankroll_history"][-500:]


def push_resolution(entry: dict) -> None:
    _state["trade_resolutions"].insert(0, entry)
    _state["trade_resolutions"] = _state["trade_resolutions"][:50]


def get_trading_mode() -> str:
    return _state.get("trading_mode", "paper")


# Orchestrator hooks — registered at startup so mode changes fully re-init
# the trading session (bankroll source, CLOB client, stats baseline)
_mode_callback = None
_live_check_callback = None
_reset_callback = None


def register_mode_callback(cb) -> None:
    global _mode_callback
    _mode_callback = cb


def register_live_check(cb) -> None:
    global _live_check_callback
    _live_check_callback = cb


def register_reset_callback(cb) -> None:
    global _reset_callback
    _reset_callback = cb


def is_paused() -> bool:
    return bool(_state.get("trading_paused"))


async def broadcast(event: str, data: Any) -> None:
    if not _clients:
        return
    msg = json.dumps({"event": event, "data": data, "ts": datetime.utcnow().isoformat()},
                     default=str)
    dead = set()
    for ws in list(_clients):  # snapshot — set may change during async iteration
        try:
            await ws.send_text(msg)
        except Exception:
            dead.add(ws)
    _clients.difference_update(dead)


@app.get("/health")
async def health():
    return {"status": "ok", "mode": _state.get("system_status")}


@app.post("/mode/{mode}")
async def set_mode(mode: str):
    if mode not in ("paper", "live"):
        return {"error": "mode must be 'paper' or 'live'"}
    _state["trading_mode"] = mode
    _settings.trading_mode = mode  # type: ignore[assignment]
    logger.info(f"Trading mode switched to {mode.upper()}")
    if mode == "paper":
        # ANY switch into paper (manual or autopilot) starts the autopilot
        # cooldown — if the user chose practice, the autopilot must not
        # immediately override that decision.
        try:
            from pathlib import Path
            from datetime import timedelta
            sf = Path(__file__).parent.parent.parent / "models" / "autopilot_state.json"
            ap = json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else {}
            ap["cooldown_until"] = (
                datetime.now(tz=timezone.utc) + timedelta(hours=_settings.autopilot_cooldown_hours)
            ).isoformat()
            sf.parent.mkdir(exist_ok=True)
            sf.write_text(json.dumps(ap, indent=2), encoding="utf-8")
        except Exception as e:
            logger.debug(f"Autopilot cooldown write failed: {e}")
    # Full session re-init: real bankroll, fresh CLOB client, reset stats
    # baseline (otherwise paper's peak triggers a phantom circuit breaker)
    if _mode_callback:
        try:
            await _mode_callback(mode)
        except Exception as e:
            logger.error(f"Mode-change re-init failed: {e}")
    await broadcast("mode_change", {"trading_mode": mode})
    return {"ok": True, "trading_mode": mode}


@app.post("/control/pause")
async def control_pause():
    """Stop OPENING new positions. Feeds, evaluation, resolution of any open
    position and data collection all keep running — only order placement stops."""
    _state["trading_paused"] = True
    logger.info("Trading PAUSED by user (no new positions will be opened)")
    await broadcast("control", {"trading_paused": True})
    return {"ok": True, "trading_paused": True}


@app.post("/control/resume")
async def control_resume():
    _state["trading_paused"] = False
    logger.info("Trading RESUMED by user")
    await broadcast("control", {"trading_paused": False})
    return {"ok": True, "trading_paused": False}


@app.post("/control/reset")
async def control_reset():
    """Fresh session: paper bankroll back to its starting amount, stats zeroed.
    In live mode it only re-baselines stats (your real money obviously can't
    be 'reset')."""
    if _reset_callback:
        try:
            await _reset_callback()
        except Exception as e:
            logger.error(f"Session reset failed: {e}")
            return {"ok": False, "error": str(e)}
    logger.info("Session RESET by user")
    return {"ok": True}


@app.post("/control/limits")
async def control_limits(body: dict):
    """Runtime-adjustable risk limits from the dashboard."""
    applied = {}
    max_pos = body.get("max_position_pct")
    if max_pos is not None:
        v = max(0.01, min(0.5, float(max_pos)))
        _settings.max_position_pct = v  # type: ignore[assignment]
        applied["max_position_pct"] = v
    min_edge = body.get("min_edge_threshold")
    if min_edge is not None:
        v = max(0.0, min(0.5, float(min_edge)))
        _settings.min_edge_threshold = v  # type: ignore[assignment]
        applied["min_edge_threshold"] = v
    max_usd = body.get("max_trade_usdc_live")
    if max_usd is not None:
        v = max(1.0, min(1000.0, float(max_usd)))
        _settings.max_trade_usdc_live = v  # type: ignore[assignment]
        applied["max_trade_usdc_live"] = v
    autopilot = body.get("autopilot_enabled")
    if autopilot is not None:
        _settings.autopilot_enabled = bool(autopilot)  # type: ignore[assignment]
        applied["autopilot_enabled"] = bool(autopilot)
    if applied:
        logger.info(f"Limits updated from dashboard: {applied}")
        update_state("limits", {
            "max_position_pct": _settings.max_position_pct,
            "min_edge_threshold": _settings.min_edge_threshold,
        })
        await broadcast("control", {"limits": _state.get("limits")})
    return {"ok": True, "applied": applied}


_agg_cache: dict = {"ts": 0.0, "data": None}

# Resolutions BEFORE this moment were measured with a stale-open bug (the
# endpoint served frozen openPrice for up to an hour); cross-validated
# measurement deployed at this timestamp — only trust stats from here on.
# Advanced to the btc_start measurement fix (2026-07-23): before this, the
# stale price-to-beat mislabeled ~12% of outcomes AND inflated engine win
# rates (lead-lag showed a fake 68% while the real wallet lost money). Only
# resolutions after this point are measured against the Binance-anchored open.
_VERIFIED_CUTOFF = "2026-07-23T20:00:00+00:00"


@app.get("/stats/aggregate")
async def stats_aggregate():
    """Win rate / PnL over clear time scopes, computed from the persisted
    resolutions file (survives restarts — unlike session stats)."""
    import time as _time
    from pathlib import Path
    from datetime import timedelta
    if _agg_cache["data"] and _time.time() - _agg_cache["ts"] < 30:
        return _agg_cache["data"]

    path = Path(__file__).parent.parent.parent / "data" / "resolutions.jsonl"
    rows = []
    if path.exists():
        with path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    rows.append(json.loads(line))
                except Exception:
                    continue

    now = datetime.now(tz=timezone.utc)
    cutoff_24h = (now - timedelta(hours=24)).isoformat()

    def _window(min_ts: str) -> dict:
        sel = [r for r in rows if r.get("ts", "") >= min_ts]
        wins = sum(1 for r in sel if r.get("won"))
        return {
            "n": len(sel),
            "wins": wins,
            "win_rate": round(wins / len(sel), 3) if sel else None,
            "pnl": round(sum(float(r.get("pnl", 0)) for r in sel), 2),
        }

    data = {
        "last_24h": _window(cutoff_24h),
        "verified": _window(_VERIFIED_CUTOFF),  # since bulletproof measurement
        "verified_since": _VERIFIED_CUTOFF,
    }
    _agg_cache.update(ts=_time.time(), data=data)
    return data


@app.get("/stats/by-engine")
async def stats_by_engine():
    """Win rate / PnL split by which strategy engine opened each bet — the
    Phase-1 measurement of whether lead-lag actually has edge. Verified era only."""
    from pathlib import Path
    path = Path(__file__).parent.parent.parent / "data" / "resolutions.jsonl"
    out: dict = {}
    if path.exists():
        with path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if r.get("ts", "") < _VERIFIED_CUTOFF:
                    continue
                eng = r.get("engine", "modelo")
                b = out.setdefault(eng, {"n": 0, "wins": 0, "pnl": 0.0})
                b["n"] += 1
                b["wins"] += 1 if r.get("won") else 0
                b["pnl"] += float(r.get("pnl", 0))
    for eng, b in out.items():
        b["win_rate"] = round(b["wins"] / b["n"], 3) if b["n"] else None
        b["pnl"] = round(b["pnl"], 2)
    return out


@app.get("/control/status")
async def control_status():
    # Autopilot progress: how close is the promotion criterion?
    autopilot_info = {
        "enabled": _settings.autopilot_enabled,
        "promote_win_rate": _settings.autopilot_promote_win_rate,
        "promote_min_bets": _settings.autopilot_promote_min_bets,
        "demote_win_rate": _settings.autopilot_demote_win_rate,
        "cooldown_hours": _settings.autopilot_cooldown_hours,
    }
    try:
        from pathlib import Path
        sf = Path(__file__).parent.parent.parent / "models" / "autopilot_state.json"
        if sf.exists():
            ap = json.loads(sf.read_text(encoding="utf-8"))
            autopilot_info["cooldown_until"] = ap.get("cooldown_until")
            autopilot_info["last_promote_ts"] = ap.get("last_promote_ts")
    except Exception:
        pass
    return {
        "trading_paused": bool(_state.get("trading_paused")),
        "max_position_pct": _settings.max_position_pct,
        "min_edge_threshold": _settings.min_edge_threshold,
        "max_trade_usdc_live": _settings.max_trade_usdc_live,
        "trading_mode": _state.get("trading_mode", "paper"),
        "autopilot": autopilot_info,
    }


@app.get("/live-check")
async def live_check():
    """Diagnose whether the system can actually place real orders right now."""
    if _live_check_callback is None:
        return {"error": "orchestrator not ready"}
    try:
        return await _live_check_callback()
    except Exception as e:
        return {"error": str(e)}


@app.get("/training-status")
async def training_status():
    """How much labeled data exists and whether a trained model is active —
    surfaced in the dashboard so 'ML signal' never looks more sophisticated
    than it actually is (heuristic rules vs a real trained classifier)."""
    from pathlib import Path
    from ..config import settings as _s

    root = Path(__file__).parent.parent.parent
    training_file = root / "data" / "training.jsonl"
    model_file = root / "models" / "xgb_btc5m.json"

    rows = 0
    if training_file.exists():
        try:
            with training_file.open(encoding="utf-8") as f:
                rows = sum(1 for _ in f)
        except Exception:
            rows = 0

    min_required = 300
    retrain_state = {}
    try:
        from ..training_pipeline import load_retrain_state
        retrain_state = load_retrain_state()
    except Exception:
        pass
    return {
        "labeled_rows": rows,
        "min_required_rows": min_required,
        "progress_pct": min(1.0, rows / min_required),
        "model_trained": model_file.exists(),
        "ml_mode": "trained_xgboost" if model_file.exists() else "heuristic_rules",
        "ml_heuristic_threshold": _s.ml_heuristic_threshold,
        # Automatic retraining loop status (runs inside the orchestrator)
        "auto_retrain": {
            "enabled": True,
            "min_new_rows": _s.retrain_min_new_rows,
            "check_every_minutes": _s.retrain_check_minutes,
            "rows_at_last_attempt": retrain_state.get("rows_at_last_attempt", 0),
            "last_attempt_ts": retrain_state.get("last_attempt_ts"),
            "last_result": retrain_state.get("last_result"),
            "last_success_ts": retrain_state.get("last_success_ts"),
        },
    }


@app.get("/state")
async def get_state():
    return _state


@app.get("/stats")
async def get_stats():
    return _state.get("session_stats")


@app.get("/trades")
async def get_trades():
    return _state.get("trade_history", [])


@app.get("/graph")
async def get_graph():
    return _state.get("graph_data", {"nodes": [], "edges": []})


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    _clients.add(ws)
    logger.info(f"WS client connected ({len(_clients)} total)")
    try:
        # Send full state on connect
        await ws.send_text(json.dumps({"event": "init", "data": _state}, default=str))
        while True:
            # Keep connection alive
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        _clients.discard(ws)
        logger.info(f"WS client disconnected ({len(_clients)} total)")
