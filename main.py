"""
MIROFISH - Polymarket BTC 5m AutoTrader
========================================
Run with:  python main.py
           python main.py --mode paper   (default, no real trades)
           python main.py --mode live    (real execution)
           python main.py --port 8888    (API port)
"""
import asyncio
import sys
import os
import signal
from pathlib import Path

import uvicorn
import typer
from loguru import logger
from dotenv import load_dotenv

load_dotenv()

# ── Loguru: level from env, rotation to logs/ ─────────────────────────────────
_log_level = os.environ.get("LOG_LEVEL", "INFO").upper()
_logs_dir = Path(__file__).parent / "logs"
_logs_dir.mkdir(exist_ok=True)
logger.remove()
logger.add(
    sys.stderr, level=_log_level, colorize=True,
    format="<green>{time:HH:mm:ss}</green> | <level>{level: <8}</level> | {message}",
)
logger.add(
    _logs_dir / "mirofish_{time:YYYY-MM-DD}.log",
    level=_log_level,
    rotation="100 MB",
    retention="30 days",
    compression="gz",
    encoding="utf-8",
)

# patch sys.path so `src` is importable
sys.path.insert(0, str(Path(__file__).parent))

from src.config import settings
from src.orchestrator import Orchestrator
from src.api.server import app as fastapi_app

cli = typer.Typer(add_completion=False)


def _validate_env(mode: str) -> None:
    """Abort early if required env vars are missing."""
    errors: list[str] = []
    if mode == "live":
        if not settings.wallet_private_key:
            errors.append("WALLET_PRIVATE_KEY is required for live mode")
        if not settings.wallet_address:
            errors.append("WALLET_ADDRESS is required for live mode")
        if not settings.polymarket_api_key:
            errors.append("POLYMARKET_API_KEY is required for live mode")
        if not settings.polymarket_api_secret:
            errors.append("POLYMARKET_API_SECRET is required for live mode")
        if not settings.polymarket_api_passphrase:
            errors.append("POLYMARKET_API_PASSPHRASE is required for live mode")
    # Note: DEEPSEEK_API_KEY is no longer required — the decision pipeline is
    # purely quantitative (LLM voting was removed as unmeasurable noise).
    if errors:
        for e in errors:
            logger.error(f"Config error: {e}")
        logger.error("Fix .env and restart. See .env.example for reference.")
        sys.exit(1)


def _print_banner(mode: str, port: int) -> None:
    print("=" * 60)
    print("  TIDAL - PREDICTOR BTC 5MIN EN POLYMARKET")
    print(f"  Mode : {mode.upper()}")
    print(f"  Port : {port}")
    print(f"  Edge : {settings.min_edge_threshold:.0%} min  |  Max pos: {settings.max_position_pct:.0%} of bankroll")
    print("=" * 60)


def _acquire_single_instance_lock() -> "object":
    """Bind a dedicated localhost port as a cross-platform single-instance lock.
    The OS releases it automatically if the process dies (no stale lockfiles).

    Why this exists: an audit found TWO bot instances running concurrently and
    writing to the same data files — the older one had lost its API port but
    its trading loop kept running headless for hours, placing orders and
    corrupting stats with stale in-memory prices. This makes that impossible."""
    import socket
    lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        lock.bind(("127.0.0.1", 48889))
        lock.listen(1)
        return lock  # held for process lifetime
    except OSError:
        logger.critical(
            "Another TIDAL instance is already running (instance lock port 48889 in use). "
            "Refusing to start a second copy — two instances would place duplicate orders "
            "and corrupt the data files. Stop the other instance first."
        )
        sys.exit(1)


async def _run_server(port: int) -> None:
    config = uvicorn.Config(
        app=fastapi_app,
        host="0.0.0.0",
        port=port,
        log_level="warning",
        lifespan="off",
    )
    server = uvicorn.Server(config)
    try:
        await server.serve()
    finally:
        # If the API server ever stops (port conflict, crash), take the WHOLE
        # process down with it. Previously a failed port bind left the trading
        # loop running invisibly with no API — the "ghost instance" bug.
        logger.critical("API server stopped — terminating entire process so the trading loop can't run headless")
        os._exit(1)


async def _main(mode: str, port: int) -> None:
    os.environ["TRADING_MODE"] = mode

    _validate_env(mode)
    _print_banner(mode, port)

    orchestrator = Orchestrator()

    loop = asyncio.get_event_loop()

    def _shutdown(sig, frame):
        logger.info(f"Received {sig.name} — shutting down...")
        for task in asyncio.all_tasks(loop):
            task.cancel()

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    logger.info(f"API server → http://localhost:{port}")
    logger.info(f"WebSocket  → ws://localhost:{port}/ws")
    logger.info(f"Dashboard  → http://localhost:3000  (start frontend separately)")

    try:
        await asyncio.gather(
            _run_server(port),
            orchestrator.run(),
        )
    except asyncio.CancelledError:
        logger.info("MIROFISH stopped.")


@cli.command()
def main(
    mode: str = typer.Option("paper", "--mode", "-m", help="paper | live"),
    port: int = typer.Option(8888, "--port", "-p", help="API port"),
):
    """TIDAL — Polymarket BTC 5m AutoTrader"""
    _lock = _acquire_single_instance_lock()  # held until process exit
    asyncio.run(_main(mode, port))


if __name__ == "__main__":
    cli()
