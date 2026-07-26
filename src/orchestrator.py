"""
Central orchestrator — the brain of TIDAL.
Wires all components together and runs the 5-minute trading loop.

The decision pipeline is PURELY QUANTITATIVE: technical + slot-state features
→ trained model probability → edge vs Polymarket implied → half-Kelly sizing.
The old consensus vote (NetworkX graph module + DeepSeek V3/R1 LLM opinions)
was removed: the LLM re-processed the same indicators the model already saw
(no new information, 3-7s latency, non-deterministic) and the graph signal was
an autocorrelation summary. Every removed component's vote is preserved in the
historical training data, where its (lack of) contribution can be measured.
"""
import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from loguru import logger

from .config import settings
from .feeds.binance import BinanceFeed
from .feeds.polymarket import PolymarketFeed
from .feeds.polyprice import ResolutionPriceFeed
from .training import TrainingCollector
from .engine.features import FeatureEngine
from .engine.ml import MLSignalEngine
from .execution.router import OrderRouter, build_final_signal
from .wallet.balance import WalletBalance
from .models import BTCCandle, OrderBook, PolyMarket, SessionStats
from .api.server import (
    update_state, push_trade, push_reasoning, push_eval, push_market_snapshot,
    push_bankroll_snapshot, push_resolution, broadcast,
    register_mode_callback, register_live_check,
)
from .persistence import (
    save_trade, save_bankroll_snapshot, save_resolution,
    load_recent_trades, load_bankroll_history, load_recent_resolutions,
)


class Orchestrator:
    def __init__(self) -> None:
        self._feature_engine = FeatureEngine()
        self._ml = MLSignalEngine()
        from .engine.leadlag import LeadLagEngine
        self._leadlag = LeadLagEngine()
        self._last_engine = "modelo"  # which engine chose the last signal
        self._router = OrderRouter()
        self._wallet = WalletBalance()
        self._price_feed = ResolutionPriceFeed()
        self._trainer = TrainingCollector()

        self._candle_buffer: list[BTCCandle] = []
        self._candle_buffer_1m: list[BTCCandle] = []
        self._current_market: PolyMarket | None = None
        # Paper mode uses virtual bankroll so trades execute regardless of real balance
        initial_bankroll = (
            Decimal(str(settings.paper_bankroll)) if not settings.is_live else Decimal("0")
        )
        self._bankroll = initial_bankroll
        self._stats = SessionStats(
            session_start=datetime.now(tz=timezone.utc),
            session_start_bankroll=self._bankroll,
            current_bankroll=self._bankroll,
            peak_bankroll=self._bankroll,
        )
        self._in_position = False
        self._running = False
        self._last_btc_tick: dict | None = None
        self._tick_history: list[dict] = []
        # v3 microstructure buffers: (epoch, yes_price) and (epoch, qty, is_buy)
        from collections import deque
        self._yes_history: deque = deque(maxlen=200)
        self._flow: deque = deque(maxlen=6000)
        self._last_eval_ts: float = 0.0
        self._opening_btc_price: float | None = None
        self._open_position: dict | None = None   # pending paper position to resolve
        self._bankroll_history: list[dict] = []  # [{ts, bankroll, pnl}]
        # Previous slot info so no-trade slots still get labeled for training
        self._prev_slot: dict | None = None       # {market_id, slot_start_iso, closes_at_iso}
        # Live mode starts with bankroll=0 (real balance unknown until the first
        # wallet refresh) — without this flag, session_start_bankroll stays at 0
        # forever and total_pnl reports your ENTIRE balance as "session profit".
        self._session_baseline_set = not settings.is_live
        # Serializes the final decision-to-order step. The eval pipeline takes
        # 5-10s (DeepSeek calls); several evaluations run concurrently and all
        # used to pass the _in_position check taken at pipeline START, then each
        # placed an order — audit found 47 duplicate real orders across 43
        # markets (e.g. 3 fills on one market within 6 seconds).
        self._exec_lock = asyncio.Lock()
        # Bumped on every paper↔live switch. An evaluation captures the epoch
        # at pipeline start and aborts at execution if it changed — a signal
        # sized under one mode's bankroll must never execute under the other's
        # (real incident: $18.31 live order sized off the $128 paper bankroll
        # while the wallet held $24.95).
        self._mode_epoch = 0

    # ── Callbacks from feeds ──────────────────────────────────────────────────

    async def on_tick(self, tick: dict) -> None:
        from datetime import datetime as _dt
        self._last_btc_tick = tick
        tick_with_ts = {**tick, "ts": _dt.now(tz=timezone.utc).isoformat()}
        # 600 ticks at ~4 Hz ≈ 2.5 min — seeds the dashboard's live pulse line
        self._tick_history.append(tick_with_ts)
        if len(self._tick_history) > 600:
            self._tick_history = self._tick_history[-600:]

        update_state("btc_tick", tick_with_ts)
        update_state("btc_tick_history", self._tick_history)
        await broadcast("btc_tick", tick_with_ts)

    async def on_candle(self, candle: BTCCandle) -> None:
        # Dedupe on append: every Binance WS reconnect re-delivers the last
        # closed kline, and reconnect storms left the SAME 5m slot in the
        # buffer 3x (observed live) — crashing the chart and skewing every
        # indicator computed over the buffer. Same-timestamp → replace.
        if self._candle_buffer and candle.timestamp <= self._candle_buffer[-1].timestamp:
            if candle.timestamp == self._candle_buffer[-1].timestamp:
                self._candle_buffer[-1] = candle
            # strictly older than the last bar → stale redelivery, drop it
        else:
            self._candle_buffer.append(candle)
        if len(self._candle_buffer) > 200:
            self._candle_buffer = self._candle_buffer[-200:]

        update_state("candle_buffer", [c.model_dump() for c in self._candle_buffer[-50:]])
        await broadcast("candle", candle.model_dump())

    async def _pm_book_features(self, market: PolyMarket) -> dict:
        """Polymarket YES order book: depth imbalance (where the real-money
        walls sit) + spread (how alive the market is). Public CLOB endpoint,
        cached 4s so the 5s eval loop does at most one fetch each."""
        import time as _time
        cache = getattr(self, "_pm_book_cache", None)
        if cache and cache["token"] == market.yes_token_id and _time.time() - cache["ts"] < 4:
            return cache["data"]
        data = {"pm_book_imb": 0.0, "pm_spread": 0.01}
        if market.yes_token_id:
            try:
                import httpx
                async with httpx.AsyncClient(timeout=5) as client:
                    r = await client.get("https://clob.polymarket.com/book",
                                         params={"token_id": market.yes_token_id})
                    book = r.json()
                # Sort explicitly — the CLOB returns levels FAR-first (first
                # deploy read the wrong end: "spread 0.93" = bid 0.04/ask 0.97,
                # the bottom of the book). Best bid = highest, best ask = lowest.
                bids = sorted((book.get("bids") or []), key=lambda b: -float(b["price"]))
                asks = sorted((book.get("asks") or []), key=lambda a: float(a["price"]))
                # Top 5 levels NEAREST the mid, size-weighted
                bid_sz = sum(float(b["size"]) for b in bids[:5])
                ask_sz = sum(float(a["size"]) for a in asks[:5])
                if bid_sz + ask_sz > 0:
                    data["pm_book_imb"] = (bid_sz - ask_sz) / (bid_sz + ask_sz)
                if bids and asks:
                    best_bid = float(bids[0]["price"])
                    best_ask = float(asks[0]["price"])
                    if best_ask > best_bid:
                        data["pm_spread"] = round(best_ask - best_bid, 4)
            except Exception as e:
                logger.debug(f"PM book fetch failed: {e}")
        self._pm_book_cache = {"token": market.yes_token_id, "ts": _time.time(), "data": data}
        return data

    def on_flow(self, qty: float, is_buy: bool) -> None:
        # Called per Binance trade (sync, hot path — just append)
        import time
        self._flow.append((time.time(), qty, is_buy))

    def _flow_imbalance_60s(self) -> float:
        """Taker buy-sell imbalance over the last 60s: +1 = all buying."""
        import time
        cutoff = time.time() - 60
        buy = sell = 0.0
        for ts, qty, is_buy in reversed(self._flow):
            if ts < cutoff:
                break
            if is_buy:
                buy += qty
            else:
                sell += qty
        total = buy + sell
        return (buy - sell) / total if total > 0 else 0.0

    def _btc_ret_15s(self) -> float:
        """BTC % move over ~15s from the tick history."""
        if len(self._tick_history) < 2 or not self._last_btc_tick:
            return 0.0
        from datetime import datetime as _dt
        now_p = float(self._last_btc_tick["price"])
        target = _dt.now(tz=timezone.utc).timestamp() - 15
        past_p = None
        for t in self._tick_history:
            if _dt.fromisoformat(t["ts"]).timestamp() >= target:
                past_p = float(t["price"])
                break
        if past_p is None or past_p <= 0:
            return 0.0
        return (now_p - past_p) / past_p * 100

    def _yes_chg_15s(self) -> float:
        """Polymarket YES price change over ~15s (lead-lag counterpart)."""
        if len(self._yes_history) < 2:
            return 0.0
        import time
        now_ts, now_yes = self._yes_history[-1]
        target = time.time() - 15
        past_yes = None
        for ts, yes in self._yes_history:
            if ts >= target:
                past_yes = yes
                break
        return (now_yes - past_yes) if past_yes is not None else 0.0

    async def on_candle_1m(self, candle: BTCCandle) -> None:
        # Feeds the v2 short-horizon momentum features (mom_1m, mom_3m, rvol).
        # Same reconnect-redelivery dedupe as on_candle.
        if self._candle_buffer_1m and candle.timestamp <= self._candle_buffer_1m[-1].timestamp:
            if candle.timestamp == self._candle_buffer_1m[-1].timestamp:
                self._candle_buffer_1m[-1] = candle
        else:
            self._candle_buffer_1m.append(candle)
        if len(self._candle_buffer_1m) > 60:
            self._candle_buffer_1m = self._candle_buffer_1m[-60:]

        if self._current_market and not self._in_position:
            await self._evaluate_and_trade()

    async def on_orderbook(self, ob: OrderBook) -> None:
        self._feature_engine.update_orderbook(ob)

    async def on_market(self, market: PolyMarket) -> None:
        import time as _time
        is_new_market = (
            self._current_market is None
            or self._current_market.market_id != market.market_id
        )
        if is_new_market:
            self._yes_history.clear()  # odds history is per-round
        self._yes_history.append((_time.time(), float(market.yes_price)))
        if is_new_market:
            logger.info(f"New market detected: {market.market_id} — resetting position lock")
            from datetime import timedelta
            slot_start = market.event_start_time or (market.closes_at - timedelta(minutes=5))

            # TIMING FIX (audit: 26% of slot outcomes were measured with the
            # wrong direction). A new market becomes tradeable ~10s BEFORE the
            # previous slot actually ends, and the old code resolved the
            # previous position at that instant — reading the "close" price
            # 10-15s early, on top of oracle staleness. Now resolution is a
            # scheduled task that sleeps until the slot's TRUE close time and
            # then reads Polymarket's own official open/close for that slot
            # (with retries until their endpoint marks it completed).
            finished_position = self._open_position
            finished_slot = self._prev_slot
            self._open_position = None
            self._in_position = False
            if finished_position or finished_slot:
                asyncio.create_task(self._finalize_slot(finished_slot, finished_position))

            # Price to beat for the NEW slot — also a scheduled task: the slot
            # hasn't even started yet at detection time. It sleeps until the
            # official start, then asks Polymarket for THEIR openPrice (the
            # number their UI shows and their oracle resolves against),
            # falling back to a live Chainlink read taken at the right moment.
            prev_open = self._opening_btc_price  # capture BEFORE nulling — the
            # staleness guard compares against it (bug found live: capturing it
            # inside the task after this None assignment made the guard a no-op
            # and Polymarket's stale open leaked through for a second slot)
            self._opening_btc_price = None
            asyncio.create_task(self._set_price_to_beat(market, slot_start, prev_open))

            self._prev_slot = {
                "market_id": market.market_id,
                "slot_start_iso": slot_start.isoformat(),
                "closes_at_iso": market.closes_at.isoformat(),
            }

        self._current_market = market
        market_data = {**market.model_dump(), "opening_btc_price": self._opening_btc_price}
        update_state("current_market", market_data)
        await broadcast("market", market_data)

        # Snapshot for history line chart
        from datetime import datetime as _dt
        snapshot = {
            "ts": _dt.now(tz=timezone.utc).isoformat(),
            "yes_price": float(market.yes_price),
            "no_price": float(market.no_price),
            "market_id": market.market_id,
        }
        push_market_snapshot(snapshot)
        logger.info(
            f"Market: {market.question[:60]} | "
            f"YES={market.yes_price} NO={market.no_price} | "
            f"T-{market.seconds_remaining:.0f}s"
        )

        # Trigger immediate eval on new market so the dashboard fills up without
        # waiting for the next 5m candle close.
        if is_new_market and not self._in_position and len(self._candle_buffer) >= 30:
            await self._evaluate_and_trade()

    # ── Core trading logic ────────────────────────────────────────────────────

    async def _evaluate_and_trade(self) -> None:
        from datetime import datetime as _dt
        market = self._current_market
        if not market or not market.is_tradeable:
            return
        eval_epoch = self._mode_epoch  # abort at execution if the mode flips mid-pipeline

        # Circuit breaker — checked FIRST, every single cycle, regardless of
        # what this cycle's signal turns out to be. Previously this lived
        # after the "SKIP → return" branch below, so on any cycle where the
        # model skipped (~94% of cycles with the untrained heuristic), the
        # breaker was never evaluated at all — drawdown could blow past the
        # configured limit for a long stretch of skipped cycles before the
        # next non-SKIP signal happened to re-check it. Audit found a live
        # session sitting at 46% drawdown (limit: 40%) for over an hour.
        if self._stats.drawdown_pct > settings.max_session_drawdown_pct:
            if settings.is_live:
                if settings.autopilot_enabled:
                    # Autopilot: a live drawdown breach demotes to PAPER with
                    # cooldown instead of freezing — hands-free recovery.
                    logger.warning(
                        f"Circuit breaker in LIVE (drawdown {self._stats.drawdown_pct:.1%}) — "
                        f"autopilot demoting to paper"
                    )
                    import json as _json
                    from pathlib import Path
                    from datetime import timedelta
                    from .api.server import set_mode
                    dd = self._stats.drawdown_pct
                    await set_mode("paper")
                    sf = Path(__file__).parent.parent / "models" / "autopilot_state.json"
                    try:
                        ap = _json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else {}
                    except Exception:
                        ap = {}
                    ap["cooldown_until"] = (
                        datetime.now(tz=timezone.utc) + timedelta(hours=settings.autopilot_cooldown_hours)
                    ).isoformat()
                    sf.parent.mkdir(exist_ok=True)
                    sf.write_text(_json.dumps(ap, indent=2), encoding="utf-8")
                    await broadcast("system_event", {
                        "icon": "🛬",
                        "text": (
                            f"PILOTO AUTOMÁTICO: freno de seguridad en DINERO REAL "
                            f"(caída {dd:.0%}) — volviendo a PRÁCTICA por "
                            f"{settings.autopilot_cooldown_hours:.0f}h"
                        ),
                        "color": "var(--orange)",
                    })
                    return
                # Autopilot off: hard stop. Only a mode toggle clears it.
                logger.warning(f"Circuit breaker: drawdown {self._stats.drawdown_pct:.1%} exceeds limit")
                update_state("system_status", "CIRCUIT_BREAKER")
                return
            # Paper: the whole point is collecting labeled data and measuring
            # the strategy honestly — freezing forever on a virtual drawdown
            # halts learning (observed overnight: CB tripped at 43% and data
            # collection stopped for hours). Log the bust as a datapoint and
            # auto-reset to a fresh virtual session.
            logger.warning(
                f"Paper session busted: drawdown {self._stats.drawdown_pct:.1%} exceeded "
                f"{settings.max_session_drawdown_pct:.0%} — auto-resetting virtual bankroll "
                f"to ${settings.paper_bankroll:.0f} so data collection continues"
            )
            drawdown_hit = self._stats.drawdown_pct
            self._bankroll = Decimal(str(settings.paper_bankroll))
            self._stats = SessionStats(
                session_start=datetime.now(tz=timezone.utc),
                session_start_bankroll=self._bankroll,
                current_bankroll=self._bankroll,
                peak_bankroll=self._bankroll,
            )
            update_state("system_status", "RUNNING")
            self._sync_stats()
            # Narrate on the dashboard — the bankroll jumping back to $100
            # with no explanation reads as a glitch (audit finding #4)
            await broadcast("system_event", {
                "icon": "🛡️",
                "text": (
                    f"Freno de seguridad: la práctica cayó {drawdown_hit:.0%} — "
                    f"saldo reiniciado a ${settings.paper_bankroll:.0f} (el aprendizaje continúa)"
                ),
                "color": "var(--orange)",
            })

        ts_now = _dt.now(tz=timezone.utc).isoformat()
        pipeline = {
            "ts": ts_now,
            "features": "pending", "ml": "pending", "final": "pending",
        }
        update_state("pipeline_state", pipeline)
        await broadcast("pipeline", pipeline)

        # 1. Features: technical (5m candles) + slot state + short momentum (1m)
        last_price = float(self._last_btc_tick["price"]) if self._last_btc_tick else None
        features = self._feature_engine.compute(
            self._candle_buffer,
            candles_1m=self._candle_buffer_1m,
            last_price=last_price,
            slot_open=self._opening_btc_price,
            seconds_remaining=market.seconds_remaining,
            micro={
                "btc_ret_15s_pct": self._btc_ret_15s(),
                "yes_chg_15s": self._yes_chg_15s(),
                "flow_imb_60s": self._flow_imbalance_60s(),
                **(await self._pm_book_features(market)),
            },
        )
        if features is None:
            logger.debug("Not enough candles for features yet")
            pipeline["features"] = "insufficient_data"
            update_state("pipeline_state", pipeline)
            return
        pipeline["features"] = "ok"
        update_state("features", features.model_dump())
        await broadcast("features", features.model_dump())

        # 2. Model probability (XGBoost if trained, heuristic fallback)
        ml_signal = self._ml.predict(features)
        pipeline["ml"] = ml_signal.direction
        update_state("pipeline_state", pipeline)
        await broadcast("pipeline", pipeline)

        # Record evaluation for training — labeled with the real outcome when
        # the slot resolves. Every eval counts, traded or not.
        try:
            self._trainer.record_evaluation(
                market_id=market.market_id,
                seconds_remaining=market.seconds_remaining,
                features=features.model_dump(exclude={"candles"}),
                yes_price=float(market.yes_price),
                no_price=float(market.no_price),
                ml_dir=ml_signal.direction,
                ml_prob=float(ml_signal.probability),
            )
        except Exception as e:
            logger.debug(f"Training record failed: {e}")

        # 2b. Lead-lag engine — mechanical mispricing (fair value vs market).
        # Runs alongside the model; whichever finds the LARGER real edge wins.
        last_price = float(self._last_btc_tick["price"]) if self._last_btc_tick else None
        ll_signal = self._leadlag.signal(
            features, market, last_price, self._opening_btc_price, market.seconds_remaining,
        )

        # 3. Build both candidate signals, pick the one with the larger edge.
        # Origin is tagged so each engine's real win rate is measured SEPARATELY
        # (Phase-1 goal: does lead-lag actually have edge?).
        final_ml = build_final_signal(ml_signal, market, self._bankroll)
        final_ll = build_final_signal(ll_signal, market, self._bankroll)
        # Lead-lag only EXECUTES if explicitly enabled (default off — verified
        # to have no real edge). It's still computed above so the dashboard can
        # show what it would do and we can keep measuring it honestly in paper.
        if (settings.leadlag_execute and final_ll.direction != "SKIP"
                and final_ll.edge > final_ml.edge):
            final, chosen_sig, engine = final_ll, ll_signal, "leadlag"
        else:
            final, chosen_sig, engine = final_ml, ml_signal, "modelo"
        self._last_engine = engine  # attached to the position for attribution

        skip_reason: str | None = None
        if final.direction == "SKIP":
            if ml_signal.direction == "SKIP" and ll_signal.direction == "SKIP":
                skip_reason = "ningún motor ve ventaja clara"
            elif final.edge <= 0:
                skip_reason = f"ventaja no positiva ({final.edge:+.1%}) tras fees"
            elif final.edge < settings.min_edge_threshold:
                skip_reason = f"ventaja {final.edge:+.1%} bajo umbral {settings.min_edge_threshold:.0%}"
            else:
                skip_reason = "monto bajo el mínimo del exchange"
            logger.info(f"SKIP: {skip_reason}")

        # Quantitative rationale for the dashboard feed — replaces the old
        # LLM prose with the actual numbers behind the decision
        reasoning_entry = {
            "ts": datetime.now(tz=timezone.utc).isoformat(),
            "market_id": market.market_id,
            "direction": final.direction,
            "model_prob": float(chosen_sig.probability),
            "model_version": chosen_sig.model_version,
            "engine": engine,  # "modelo" or "leadlag" — which strategy decided
            "ml_prob": float(ml_signal.probability),
            "ll_dir": ll_signal.direction,
            "implied_prob": float(final.implied_probability),
            "edge": float(final.edge),
            "skip_reason": skip_reason,
            "drivers": {
                "slot_move_pct": round(features.slot_move_pct, 3),
                "secs_remaining": round(market.seconds_remaining),
                "mom_1m_pct": round(features.mom_1m_pct, 3),
                "rsi_14": round(features.rsi_14, 1),
                "macd_hist": round(features.macd_hist, 2),
                "ob_imbalance": round(features.ob_imbalance, 2),
                # v3-v5 signals — the user should SEE what the brain sees
                "pm_book_imb": round(features.pm_book_imb, 2),
                "flow_imb_60s": round(features.flow_imb_60s, 2),
                "rsi_14_1m": round(features.rsi_14_1m, 1),
            },
        }
        push_reasoning(reasoning_entry)
        await broadcast("reasoning", reasoning_entry)

        update_state("last_signal", final.model_dump())
        await broadcast("signal", final.model_dump())
        pipeline["final"] = final.direction
        update_state("pipeline_state", pipeline)
        await broadcast("pipeline", pipeline)

        # Push to eval history (the line chart will use this)
        btc_price = float(self._last_btc_tick["price"]) if self._last_btc_tick else 0.0
        eval_entry = {
            "ts": ts_now,
            "direction": final.direction,
            "edge": float(final.edge),
            "estimated_prob": float(final.estimated_probability),
            "implied_prob": float(final.implied_probability),
            "yes_price": float(market.yes_price),
            "btc_price": btc_price,
            "ml_dir": ml_signal.direction,
            "ml_prob": float(ml_signal.probability),
            "rsi": float(features.rsi_14),
            "macd_hist": float(features.macd_hist),
        }
        push_eval(eval_entry)
        await broadcast("eval", eval_entry)

        logger.info(
            f"FinalSignal: {final.direction} | edge={final.edge:+.3f} | "
            f"${final.usdc_amount} | kelly={final.kelly_fraction:.3f}"
        )

        if final.direction == "SKIP":
            self._stats.skipped += 1
            self._sync_stats()
            return

        # User pressed PAUSE: keep evaluating (data collection continues, the
        # dashboard stays alive) but never open a position.
        from .api.server import is_paused
        if is_paused():
            self._stats.skipped += 1
            self._sync_stats()
            return

        # REGIME FILTER: dead market → the expected 5-min move is smaller than
        # spread+fees, so any modeled "edge" is noise. Evaluation continues
        # (data is data), only execution is blocked.
        if features.rvol_5m_pct < settings.min_rvol_regime_pct and features.rvol_5m_pct > 0:
            logger.info(
                f"SKIP: mercado plano (vol 1m {features.rvol_5m_pct:.3f}% < "
                f"{settings.min_rvol_regime_pct:.3f}%)"
            )
            # Narrate ONCE per round — otherwise the dashboard shows an edge
            # with no bet and no explanation (confusing); but every-5s spam
            # during a flat hour would be worse
            if getattr(self, "_regime_narrated_slot", None) != market.market_id:
                self._regime_narrated_slot = market.market_id
                await broadcast("system_event", {
                    "icon": "🌫️",
                    "text": (
                        f"Mercado plano: hay señal pero BTC casi no se mueve "
                        f"(vol {features.rvol_5m_pct:.3f}%) — el movimiento esperado no paga "
                        f"los costos, mejor no arriesgar esta ronda"
                    ),
                    "color": "var(--text-muted)",
                })
            self._stats.skipped += 1
            self._sync_stats()
            return

        # Timing rule: never OPEN with the slot nearly over. Late entries at
        # ~50c are near-pure coinflips minus costs (audit: 13/101 real fills
        # happened inside the final minute).
        if market.seconds_remaining < settings.min_execution_seconds:
            logger.info(
                f"SKIP: only {market.seconds_remaining:.0f}s left in slot "
                f"(min to open: {settings.min_execution_seconds:.0f}s)"
            )
            self._stats.skipped += 1
            self._sync_stats()
            return

        # 8. Execute — claim the position slot under a lock. Multiple eval
        # coroutines run concurrently (pipeline takes 5-10s); without this,
        # each one passed the _in_position check taken at pipeline start and
        # placed its own order (47 duplicate real orders found in audit).
        async with self._exec_lock:
            if self._in_position:
                logger.debug("Execution skipped — another evaluation already opened this slot")
                return
            if not self._current_market or self._current_market.market_id != market.market_id:
                logger.debug("Execution skipped — market changed while pipeline was running")
                return
            if eval_epoch != self._mode_epoch:
                logger.warning(
                    "Execution ABORTED — trading mode changed while this evaluation was in "
                    "flight (its sizing used the previous mode's bankroll)"
                )
                return
            # LIVE hard clamp, re-checked at the moment of execution against the
            # CURRENT real bankroll (not whatever it was when sizing happened):
            # never more than max_position_pct of real money, never more than
            # the absolute $ ceiling. Both adjustable from the dashboard.
            if settings.is_live:
                cap = min(
                    self._bankroll * Decimal(str(settings.max_position_pct)),
                    Decimal(str(settings.max_trade_usdc_live)),
                )
                if final.usdc_amount > cap:
                    if cap < Decimal(str(settings.min_trade_usdc)):
                        logger.warning(
                            f"LIVE clamp: cap ${cap:.2f} is below the exchange minimum — skipping trade"
                        )
                        self._stats.skipped += 1
                        self._sync_stats()
                        return
                    logger.warning(
                        f"LIVE clamp: resizing order ${final.usdc_amount} → ${cap:.2f} "
                        f"(bankroll ${self._bankroll:.2f}, max {settings.max_position_pct:.0%}, "
                        f"ceiling ${settings.max_trade_usdc_live:.2f})"
                    )
                    final = final.model_copy(update={"usdc_amount": cap.quantize(Decimal("0.01"))})
            self._in_position = True

        try:
            result = await self._router.execute(final, market)
            update_state("last_trade", result.model_dump())
            push_trade(result.model_dump())
            await broadcast("trade", result.model_dump())

            if not result.is_success:
                # Order failed/rejected/unfilled — release the lock so the next
                # eval cycle can retry within the same slot
                self._in_position = False
            self._stats.total_trades += 1
            if result.is_success:
                # Paper: deduct from virtual bankroll immediately (mirrors real settlement).
                # Live: real bankroll updates via the next wallet refresh — don't double-count.
                if not settings.is_live:
                    self._bankroll -= result.filled_amount
                # Track open position for resolution at cycle end (both modes).
                # fee_rate: taker pays it in live; paper ALWAYS carries it as a
                # conservative bound — paper can't simulate maker adverse
                # selection (your resting bid fills preferentially when flow is
                # against you), so instead paper prices trades as if paying the
                # taker fee. If the strategy is profitable under that handicap,
                # live-maker should do at least as well; the old fee-free paper
                # systematically overstated results vs live.
                from datetime import timedelta
                self._open_position = {
                    "side": result.side,
                    "amount": float(result.filled_amount),
                    "price": float(result.avg_price),
                    "market_id": result.market_id,
                    "ts": result.timestamp.isoformat(),
                    "fee_rate": (
                        market.taker_fee_rate
                        if (settings.execution_style == "taker" or not settings.is_live)
                        else 0.0
                    ),
                    "slot_start": (
                        market.event_start_time or (market.closes_at - timedelta(minutes=5))
                    ).isoformat(),
                    "btc_start_fallback": self._opening_btc_price,
                    "engine": self._last_engine,  # attribution: which strategy opened this
                }
                save_trade(result.model_dump())
                logger.success(
                    f"Trade executed: {result.side} ${result.filled_amount} "
                    f"@ {result.avg_price} [{result.status}] | bankroll=${self._bankroll:.2f}"
                )
        except Exception as e:
            logger.error(f"Trade execution error: {e}")
            self._in_position = False

        self._sync_stats()

    async def _on_mode_change(self, mode: str) -> None:
        """Frontend toggled paper↔live. A mode switch is a NEW session:
        different bankroll universe, fresh stats baseline. Without the reset,
        paper's peak_bankroll ($100 virtual) vs live's real balance (~$45)
        reads as a 55% drawdown and trips the circuit breaker instantly."""
        logger.info(f"Mode → {mode.upper()}: re-initializing session")
        self._mode_epoch += 1  # invalidate any evaluation currently in flight
        self._open_position = None
        self._in_position = False

        if mode == "live":
            # Fresh CLOB client + real balance right now (not in 30s)
            self._router._poly_client = None
            self._router._init_poly()
            info = await self._wallet.refresh()
            update_state("wallet", info)
            await broadcast("wallet", info)
            real = Decimal(info.get("total_usdc", "0"))
            self._bankroll = real
            if real <= 0:
                logger.error("LIVE mode but wallet balance is $0 — orders will be blocked")
            if self._router._poly_client is None:
                logger.error("LIVE mode but CLOB client failed to connect — check credentials")
        else:
            self._bankroll = Decimal(str(settings.paper_bankroll))

        self._stats = SessionStats(
            session_start=datetime.now(tz=timezone.utc),
            session_start_bankroll=self._bankroll,
            current_bankroll=self._bankroll,
            peak_bankroll=self._bankroll,
        )
        # Baseline is already correctly set above (real balance for live, virtual
        # for paper) — mark it so the periodic wallet refresh doesn't overwrite it.
        self._session_baseline_set = True
        update_state("system_status", "RUNNING")  # clears CIRCUIT_BREAKER
        self._sync_stats()
        logger.success(f"Session re-initialized: mode={mode.upper()} bankroll=${self._bankroll:.2f}")

    async def _reset_session(self) -> None:
        """User pressed RESET on the dashboard: fresh session baseline.
        Paper: virtual bankroll back to its starting amount. Live: stats
        re-baseline against the current real balance (money can't be reset)."""
        self._open_position = None
        self._in_position = False
        if settings.is_live:
            await self._refresh_wallet()  # re-read the real balance right now
        else:
            self._bankroll = Decimal(str(settings.paper_bankroll))
        self._stats = SessionStats(
            session_start=datetime.now(tz=timezone.utc),
            session_start_bankroll=self._bankroll,
            current_bankroll=self._bankroll,
            peak_bankroll=self._bankroll,
        )
        self._session_baseline_set = True
        update_state("system_status", "RUNNING")
        self._sync_stats()
        await broadcast("heartbeat", {
            "ts": datetime.now(tz=timezone.utc).isoformat(),
            "stats": self._stats.model_dump(),
            "in_position": False,
            "market_seconds_remaining": self._current_market.seconds_remaining if self._current_market else 0,
        })
        logger.success(f"Session reset: bankroll=${self._bankroll:.2f}")

    async def _live_check(self) -> dict:
        """Everything needed to place a real order, verified live."""
        m = self._current_market
        creds_ok = bool(
            settings.wallet_private_key and settings.polymarket_api_key
            and settings.polymarket_api_secret and settings.polymarket_api_passphrase
        )
        if settings.is_live:
            self._router._init_poly()
        checks = {
            "trading_mode": settings.trading_mode,
            "execution_style": settings.execution_style,
            "credentials_present": creds_ok,
            "clob_client_connected": self._router._poly_client is not None,
            "bankroll_usdc": float(self._bankroll),
            "bankroll_ok": self._bankroll > 0,
            "market_id": m.market_id if m else None,
            "market_is_real": bool(m and m.yes_token_id),
            "market_tradeable": bool(m and m.is_tradeable),
            "market_fee_rate": m.taker_fee_rate if m else None,
            "min_edge_threshold": settings.min_edge_threshold,
            "circuit_breaker_active": False,
        }
        from .api.server import _state as _srv_state
        checks["circuit_breaker_active"] = _srv_state.get("system_status") == "CIRCUIT_BREAKER"
        checks["ready_for_live"] = (
            settings.is_live and creds_ok and checks["clob_client_connected"]
            and checks["bankroll_ok"] and checks["market_is_real"]
            and not checks["circuit_breaker_active"]
        )
        return checks

    def _binance_1m_open(self, slot_start: datetime) -> float | None:
        """Open of the exact Binance 1m candle at the slot boundary — an
        independent reference to validate Polymarket's cached openPrice."""
        target = int(slot_start.timestamp())
        for c in reversed(self._candle_buffer_1m):
            if int(c.timestamp.timestamp()) == target:
                return float(c.open)
        return None

    def _binance_1m_close(self, minute_start: datetime) -> float | None:
        """Close of the Binance 1m candle starting at minute_start (pass the
        slot's LAST minute to approximate the slot close)."""
        target = int(minute_start.timestamp())
        for c in reversed(self._candle_buffer_1m):
            if int(c.timestamp.timestamp()) == target:
                return float(c.close)
        return None

    async def _fetch_1m_kline(self, minute_start: datetime) -> tuple[float, float] | None:
        """(open, close) of the exact Binance 1m candle via REST — used when
        the in-memory buffer has gaps from WS reconnects. That gap was the
        residual hole letting stale official opens slip past cross-validation
        (audit: btc_start frozen at 64148 across 4 slots because the reference
        lookup returned None during a reconnect window → no correction)."""
        try:
            import httpx
            from .feeds.binance import REST_HOSTS
            target = int(minute_start.timestamp())
            params = {
                "symbol": "BTCUSDT", "interval": "1m",
                "startTime": target * 1000, "limit": 1,
            }
            async with httpx.AsyncClient(timeout=10) as client:
                for host in REST_HOSTS:
                    try:
                        r = await client.get(f"{host}/api/v3/klines", params=params)
                        r.raise_for_status()
                        k = r.json()
                        if k and k[0][0] // 1000 == target:
                            return float(k[0][1]), float(k[0][4])
                    except Exception:
                        continue
        except Exception as e:
            logger.debug(f"1m kline REST fetch failed: {e}")
        return None

    async def _set_price_to_beat(
        self, market: PolyMarket, slot_start: datetime, prev_open: float | None = None,
    ) -> None:
        """SELF-CORRECTING price to beat. Polymarket's endpoint can serve a
        stale openPrice for MINUTES into a slot (audit: our UI said $64,124
        while their real price-to-beat was $64,047 — users compared the two
        sites side by side). So:
        1. Apply a PROVISIONAL value at the boundary (fresh Chainlink read —
           the same oracle their round resolves against).
        2. Keep re-polling their official openPrice through the slot and only
           accept it when it stops repeating the previous slot's value AND
           agrees (±0.3%) with the independent Binance 1m open of this exact
           minute — then upgrade display + features to the official number.

        prev_open is the PREVIOUS slot's opening price, captured by the caller
        before it clears the shared state — the staleness guard needs it."""
        try:
            async def apply(price: float, source: str) -> None:
                if self._current_market and self._current_market.market_id == market.market_id:
                    self._opening_btc_price = price
                    logger.info(f"Price to beat ({source}): ${price:,.2f}")
                    market_data = {**market.model_dump(), "opening_btc_price": price}
                    update_state("current_market", market_data)
                    await broadcast("market", market_data)

            wait = (slot_start - datetime.now(tz=timezone.utc)).total_seconds() + 2.0
            if wait > 0:
                await asyncio.sleep(min(wait, 320))

            # 1. Provisional: live on-chain read at the boundary (tick fallback)
            provisional = await self._price_feed.get_live_price()
            if provisional is None and self._last_btc_tick:
                provisional = float(self._last_btc_tick["price"])
            if provisional is not None:
                await apply(provisional, "Chainlink provisional")

            # 2. Refine: poll the official number for up to ~3.5 minutes
            for attempt in range(14):
                if not self._current_market or self._current_market.market_id != market.market_id:
                    return  # slot already superseded
                official = await self._price_feed.get_slot_prices(slot_start)
                candidate = official.get("open") if official else None
                if candidate:
                    stale_repeat = prev_open is not None and candidate == prev_open
                    ref = self._binance_1m_open(slot_start)
                    if ref is None:
                        k = await self._fetch_1m_kline(slot_start)
                        ref = k[0] if k else None
                    if ref is None and self._last_btc_tick:
                        ref = float(self._last_btc_tick["price"])
                    # TIGHT tolerance (0.03% ≈ $19 at $64k). The old 0.3%
                    # (~$194) let a FROZEN endpoint value through: their
                    # /crypto-price served the 22:00 open for the 22:10 slot
                    # ($44 off — bigger than a typical 5-min move, enough to
                    # flip win/loss). Rejecting is always safe: our fallback
                    # is our own Chainlink read, which is the oracle this
                    # market actually resolves against per its own rules.
                    agrees = ref is not None and abs(candidate - ref) / ref < 0.0003
                    if not stale_repeat and agrees:
                        if candidate != self._opening_btc_price:
                            await apply(candidate, "Polymarket oficial")
                        return
                    if attempt == 0 and ref is not None:
                        logger.warning(
                            f"Polymarket openPrice {candidate:.2f} rejected for this slot "
                            f"(real open {ref:.2f}, diff ${abs(candidate - ref):.2f}) — "
                            f"their endpoint is serving stale data; using our Chainlink read"
                        )
                await asyncio.sleep(5 if attempt < 4 else 15)
            logger.debug("Official openPrice never validated — provisional Chainlink value stands")
        except Exception as e:
            logger.warning(f"Price-to-beat task failed: {e}")

    async def _finalize_slot(self, slot_info: dict | None, pos: dict | None) -> None:
        """Scheduled when a slot's market is superseded: sleep until the slot's
        TRUE close time, then resolve against Polymarket's OFFICIAL open/close
        for that slot (retrying until their endpoint marks it completed).
        Handles both position resolution and training-label flushing, so labels
        and W/L always come from the same official numbers."""
        try:
            slot_start_iso = (pos or slot_info or {}).get("slot_start") or (slot_info or {}).get("slot_start_iso")
            closes_at_iso = (slot_info or {}).get("closes_at_iso")
            market_id = (pos or {}).get("market_id") or (slot_info or {}).get("market_id")
            if not slot_start_iso:
                return
            from datetime import timedelta
            slot_start = datetime.fromisoformat(slot_start_iso)
            closes_at = (
                datetime.fromisoformat(closes_at_iso) if closes_at_iso
                else slot_start + timedelta(minutes=5)
            )

            # Wait for the slot to REALLY end (+3s so the oracle can print)
            wait = (closes_at - datetime.now(tz=timezone.utc)).total_seconds() + 3.0
            if wait > 0:
                await asyncio.sleep(min(wait, 320))

            # Poll the official endpoint until it reports completed (up to ~30s)
            btc_start: float | None = None
            btc_end: float | None = None
            for attempt in range(10):
                official = await self._price_feed.get_slot_prices(slot_start)
                if official and official.get("open") and official.get("close"):
                    btc_start, btc_end = official["open"], official["close"]
                    if official.get("completed"):
                        break  # authoritative — stop polling
                await asyncio.sleep(3)

            # CROSS-VALIDATION against Binance 1m candles. Polymarket's endpoint
            # was caught serving a FROZEN openPrice for 8 consecutive slots even
            # with completed=true (btc_start=64328 repeated while real opens
            # moved) — silently corrupting W/L calls and training labels. If the
            # official number diverges >0.05% (~$30) from the exact Binance
            # minute, the Binance value is closer to the truth than a stale read.
            ref_open = self._binance_1m_open(slot_start)
            ref_close = self._binance_1m_close(closes_at - timedelta(minutes=1))
            # Buffer gap (WS reconnect)? Fetch the exact candles via REST —
            # NEVER validate against nothing.
            if ref_open is None:
                k = await self._fetch_1m_kline(slot_start)
                ref_open = k[0] if k else None
            if ref_close is None:
                k = await self._fetch_1m_kline(closes_at - timedelta(minutes=1))
                ref_close = k[1] if k else None
            # 0.03% tolerance (was 0.05%): their endpoint froze for a full hour
            # serving one slot's open for every later slot — a $44 error that
            # silently flips outcomes AND poisons training labels.
            if btc_start is not None and ref_open is not None and abs(btc_start - ref_open) / ref_open > 0.0003:
                # Use BINANCE ref_open — the ground-truth slot open. The old
                # code replaced the diverging value with btc_start_fallback
                # (our Chainlink boundary read), but THAT read is exactly what's
                # contaminated: taken slightly early/late, it lags the true slot
                # open and biases the outcome toward the direction price was
                # moving. That circular error made the lead-lag engine look 68%
                # when its real win rate is ~51% (audit: real wallet lost money
                # while resolutions declared +$900). Binance's 5m open is the
                # exchange's authoritative slot boundary — trust it.
                logger.warning(
                    f"Recorded open {btc_start:.2f} diverges from Binance slot open {ref_open:.2f} "
                    f"(stale boundary read) — resolving with Binance {ref_open:.2f} for slot {market_id}"
                )
                btc_start = ref_open
            if btc_end is not None and ref_close is not None and abs(btc_end - ref_close) / ref_close > 0.0003:
                logger.warning(
                    f"Official close {btc_end:.2f} diverges from Binance 1m close {ref_close:.2f} "
                    f"(stale endpoint) — using Binance for slot {market_id}"
                )
                btc_end = ref_close

            # Fallbacks only if the official endpoint never delivered
            if btc_start is None:
                btc_start = ref_open
            if btc_end is None:
                btc_end = ref_close
            if btc_end is None:
                btc_end = await self._price_feed.get_live_price()
            if btc_end is None and self._last_btc_tick:
                btc_end = float(self._last_btc_tick["price"])
            if btc_start is None and pos:
                btc_start = pos.get("btc_start_fallback")
            if btc_start is None or btc_end is None:
                # Last resort: the exact Binance 5m kline for this slot. Not
                # the official oracle, but a close proxy — better than losing
                # the label entirely (observed when a network blip took out
                # every live source at once).
                try:
                    import httpx
                    from .feeds.binance import REST_HOSTS
                    params = {
                        "symbol": "BTCUSDT", "interval": "5m",
                        "startTime": int(slot_start.timestamp() * 1000), "limit": 1,
                    }
                    async with httpx.AsyncClient(timeout=10) as client:
                        for host in REST_HOSTS:
                            try:
                                r = await client.get(f"{host}/api/v3/klines", params=params)
                                r.raise_for_status()
                                k = r.json()
                                if k:
                                    btc_start = btc_start if btc_start is not None else float(k[0][1])
                                    btc_end = btc_end if btc_end is not None else float(k[0][4])
                                    logger.info(f"Slot {market_id} finalized via Binance kline fallback")
                                    break
                            except Exception:
                                continue
                except Exception as e:
                    logger.debug(f"Binance kline fallback failed: {e}")
            if btc_start is None or btc_end is None:
                logger.warning(f"Cannot finalize slot {market_id} — no price data available")
                return

            # Label buffered evaluations with the official outcome → training.jsonl
            if market_id:
                self._trainer.label_and_flush(market_id, btc_start, btc_end)

            if not pos:
                return

            # Polymarket rule: resolves "Up" if end price >= start price (ties go Up)
            btc_went_up = btc_end >= btc_start
            side = pos["side"]
            amount = Decimal(str(pos["amount"]))
            price = Decimal(str(max(0.01, pos["price"])))

            won = (side == "YES" and btc_went_up) or (side == "NO" and not btc_went_up)
            if won:
                shares = amount / price
                fee_rate = Decimal(str(pos.get("fee_rate", 0.0)))
                fee = shares * fee_rate * min(price, Decimal("1") - price)
                payout = shares - fee             # $1/share minus fee
                pnl = payout - amount              # MODELED pnl — diagnostic; real pnl = bankroll delta
                if not settings.is_live:
                    self._bankroll += payout
                self._stats.winning_trades += 1
            else:
                pnl = -amount                     # loss (already deducted at trade time in paper mode)

            self._stats.estimated_pnl += pnl
            self._sync_stats()

            result_entry = {
                "ts": datetime.now(tz=timezone.utc).isoformat(),
                "side": side,
                "won": won,
                "pnl": float(pnl),
                "btc_start": btc_start,
                "btc_end": btc_end,
                "amount": float(amount),
                "mode": "live" if settings.is_live else "paper",
                "engine": pos.get("engine", "modelo"),  # attribution
            }
            push_resolution(result_entry)
            save_resolution(result_entry)
            await broadcast("resolution", result_entry)
            mode_tag = "LIVE" if settings.is_live else "PAPER"
            logger.info(
                f"[{mode_tag} RESOLVED] {side} {'WON' if won else 'LOST'} | "
                f"BTC {btc_start:.0f}→{btc_end:.0f} | PnL {'+' if float(pnl) >= 0 else ''}{float(pnl):.2f}"
            )
            if settings.is_live:
                try:
                    await self._refresh_wallet()
                except Exception as e:
                    logger.debug(f"Post-resolution wallet refresh failed: {e}")
        except Exception as e:
            logger.error(f"Slot finalization failed: {e}")

    def _sync_stats(self) -> None:
        self._stats.current_bankroll = self._bankroll
        if self._bankroll > self._stats.peak_bankroll:
            self._stats.peak_bankroll = self._bankroll
        update_state("session_stats", self._stats.model_dump())
        # Snapshot bankroll history for P&L chart
        from datetime import datetime as _dt
        snap = {
            "ts": _dt.now(tz=timezone.utc).isoformat(),
            "bankroll": float(self._bankroll),
            "pnl": float(self._stats.realized_pnl),
        }
        self._bankroll_history.append(snap)
        if len(self._bankroll_history) > 500:
            self._bankroll_history = self._bankroll_history[-500:]
        push_bankroll_snapshot(snap)
        save_bankroll_snapshot(snap)

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    async def run(self) -> None:
        self._running = True
        update_state("system_status", "STARTING")
        logger.info("Orchestrator starting...")

        # Let the API layer trigger full session re-init on mode toggle,
        # and expose the live-readiness diagnostic at GET /live-check
        register_mode_callback(self._on_mode_change)
        register_live_check(self._live_check)
        from .api.server import register_reset_callback
        register_reset_callback(self._reset_session)

        # Pre-load historical candles so features are ready immediately
        binance = BinanceFeed(
            on_candle=self.on_candle,
            on_orderbook=self.on_orderbook,
            on_tick=self.on_tick,
            on_candle_1m=self.on_candle_1m,
            on_flow=self.on_flow,
        )
        poly = PolymarketFeed(on_market=self.on_market)

        # Restore persisted history so dashboard shows previous session data
        from .api.server import _state as _srv_state
        prior_trades = load_recent_trades(50)
        if prior_trades:
            _srv_state["trade_history"] = prior_trades
            logger.info(f"Restored {len(prior_trades)} trades from disk")
        prior_bankroll = load_bankroll_history(500)
        if prior_bankroll:
            _srv_state["bankroll_history"] = prior_bankroll
        prior_resolutions = load_recent_resolutions(50)
        if prior_resolutions:
            _srv_state["trade_resolutions"] = prior_resolutions

        logger.info("Loading 100 historical candles...")
        try:
            historical = await binance.fetch_historical(limit=100)
            self._candle_buffer = historical
            candle_dicts = [c.model_dump() for c in historical[-50:]]
            update_state("candle_buffer", candle_dicts)
            # Push to any WebSocket clients already connected (frontend beat the 3s wait)
            await broadcast("candle_batch", candle_dicts)
        except Exception as e:
            # Non-fatal: features need 30 candles, so the pipeline warms up from
            # the live stream (~2.5h) instead of crashing the whole app
            logger.error(f"Historical candle load failed ({e}) — starting with live stream only")

        try:
            # 1m history so v2 momentum features are ready immediately
            self._candle_buffer_1m = await binance.fetch_historical(limit=60, interval="1m")
        except Exception as e:
            logger.warning(f"1m historical load failed ({e}) — momentum warms up from stream")

        # Initial wallet balance — also initializes bankroll
        await self._refresh_wallet()

        update_state("system_status", "RUNNING")
        logger.success(f"TIDAL ready — mode={settings.trading_mode.upper()} — bankroll=${self._bankroll}")

        try:
            await asyncio.gather(
                binance.start(),
                poly.start(),
                self._wallet_loop(),
                self._periodic_eval_loop(),
                self._heartbeat(),
                self._auto_retrain_loop(),
                self._autopilot_loop(),
            )
        finally:
            # Graceful shutdown — close all feeds and HTTP clients
            self._running = False
            logger.info("Orchestrator shutting down — closing feeds...")
            await binance.stop()
            await poly.stop()
            await self._wallet.close()
            await self._price_feed.close()
            logger.info("Orchestrator stopped cleanly")

    async def _refresh_wallet(self) -> None:
        info = await self._wallet.refresh()
        update_state("wallet", info)
        await broadcast("wallet", info)

        new_bankroll = Decimal(info.get("total_usdc", "0"))
        if settings.is_live and new_bankroll > 0:
            # Live mode: track real balance
            if not self._session_baseline_set:
                # First real balance we've seen this session — this IS the
                # baseline, not a gain. Without this, total_pnl would report
                # your entire account balance as "profit since session start".
                self._stats.session_start_bankroll = new_bankroll
                self._session_baseline_set = True
            if self._stats.peak_bankroll == 0:
                self._stats.peak_bankroll = new_bankroll
            self._bankroll = new_bankroll
            self._stats.current_bankroll = new_bankroll
            if new_bankroll > self._stats.peak_bankroll:
                self._stats.peak_bankroll = new_bankroll
            update_state("session_stats", self._stats.model_dump())
        elif not settings.is_live:
            # Paper mode: keep virtual bankroll, just sync the display
            self._stats.current_bankroll = self._bankroll
            update_state("session_stats", self._stats.model_dump())

    async def _wallet_loop(self) -> None:
        # Refresh on-chain balance every 30s
        while self._running:
            await asyncio.sleep(30)
            try:
                await self._refresh_wallet()
            except Exception as e:
                logger.debug(f"Wallet refresh error: {e}")

    async def _auto_retrain_loop(self) -> None:
        """Fully automatic model retraining — no manual train_model.py needed.
        Every retrain_check_minutes, if at least retrain_min_new_rows NEW
        labeled rows accumulated since the last attempt, run the multi-fold
        training pipeline in a worker thread (XGBoost is CPU-bound; a thread
        keeps the event loop responsive). If validation passes, the new model
        is hot-swapped into MLSignalEngine immediately — no restart."""
        from .training_pipeline import (
            train_and_maybe_save, count_labeled_rows,
            load_retrain_state, save_retrain_state,
        )
        await asyncio.sleep(60)  # warm-up
        while self._running:
            try:
                state = load_retrain_state()
                rows_now = count_labeled_rows()
                new_rows = rows_now - int(state.get("rows_at_last_attempt", 0))
                if new_rows >= settings.retrain_min_new_rows:
                    logger.info(
                        f"Auto-retrain: {new_rows} new labeled rows since last attempt "
                        f"({rows_now} total) — training in background..."
                    )
                    loop = asyncio.get_running_loop()
                    summary = await loop.run_in_executor(None, train_and_maybe_save)
                    state["rows_at_last_attempt"] = rows_now
                    state["last_attempt_ts"] = summary["ts"]
                    state["last_result"] = (
                        "saved" if summary["saved"] else summary.get("reason", "not saved")
                    )
                    if summary["saved"]:
                        state["last_success_ts"] = summary["ts"]
                        reloaded = self._ml.reload()
                        logger.success(
                            f"Auto-retrain: new model deployed and hot-loaded "
                            f"(active={reloaded}) — avg acc {summary.get('avg_acc', 0):.1%} "
                            f"vs baseline {summary.get('avg_baseline', 0):.1%}"
                        )
                        await broadcast("model_retrained", {
                            "ts": summary["ts"],
                            "rows": summary["rows"],
                            "avg_acc": summary.get("avg_acc"),
                            "avg_baseline": summary.get("avg_baseline"),
                        })
                    else:
                        logger.info(f"Auto-retrain: model NOT replaced — {state['last_result']}")
                        # Narrate the rejection too — otherwise the progress
                        # bar resets "mysteriously" (audit finding #4/#8)
                        await broadcast("system_event", {
                            "icon": "🧠",
                            "text": (
                                f"Re-entrenamiento: el retador no superó al campeón — "
                                f"se mantiene el modelo actual ({rows_now} ejemplos acumulados)"
                            ),
                            "color": "var(--purple)",
                        })
                    save_retrain_state(state)
            except Exception as e:
                logger.warning(f"Auto-retrain loop error: {e}")
            await asyncio.sleep(settings.retrain_check_minutes * 60)

    async def _autopilot_loop(self) -> None:
        """Hands-free paper↔live switching on hard evidence — the user asked
        for zero-attention operation. Every 5 minutes:

        PROMOTE paper→live when ALL hold:
          - autopilot enabled, not inside the post-demotion cooldown
          - last `autopilot_promote_min_bets` resolved bets (bulletproof
            measurement era only) sustain >= promote_win_rate AND PnL > 0
          - real wallet holds >= autopilot_min_wallet_usdc

        DEMOTE live→paper when EITHER:
          - the most recent `autopilot_demote_window` bets fall below
            demote_win_rate (edge decayed — stop paying to find out), or
          - the live circuit breaker trips (handled where the CB fires)

        Every switch is narrated on the dashboard with its reason, and any
        switch into paper starts the cooldown so it can't flip-flop."""
        import json as _json
        from pathlib import Path
        from datetime import timedelta
        from .api.server import set_mode, _VERIFIED_CUTOFF
        state_file = Path(__file__).parent.parent / "models" / "autopilot_state.json"

        def _load_state() -> dict:
            try:
                return _json.loads(state_file.read_text(encoding="utf-8"))
            except Exception:
                return {}

        def _save_state(s: dict) -> None:
            try:
                state_file.parent.mkdir(exist_ok=True)
                state_file.write_text(_json.dumps(s, indent=2), encoding="utf-8")
            except Exception:
                pass

        await asyncio.sleep(90)  # warm-up
        while self._running:
            try:
                if settings.autopilot_enabled:
                    res_file = Path(__file__).parent.parent / "data" / "resolutions.jsonl"
                    rows: list[dict] = []
                    if res_file.exists():
                        with res_file.open(encoding="utf-8") as f:
                            for line in f:
                                try:
                                    r = _json.loads(line)
                                    if r.get("ts", "") >= _VERIFIED_CUTOFF:
                                        rows.append(r)
                                except Exception:
                                    continue

                    ap = _load_state()
                    now = datetime.now(tz=timezone.utc)
                    cooldown_until = ap.get("cooldown_until", "")
                    in_cooldown = cooldown_until and now.isoformat() < cooldown_until

                    if not settings.is_live:
                        # ---- consider PROMOTION ----
                        window = rows[-settings.autopilot_promote_min_bets:]
                        enough = len(window) >= settings.autopilot_promote_min_bets
                        if enough and not in_cooldown:
                            wins = sum(1 for r in window if r.get("won"))
                            wr = wins / len(window)
                            pnl = sum(float(r.get("pnl", 0)) for r in window)
                            wallet_usd = float((await self._wallet.refresh()).get("total_usdc", "0"))
                            if (wr >= settings.autopilot_promote_win_rate and pnl > 0
                                    and wallet_usd >= settings.autopilot_min_wallet_usdc):
                                logger.success(
                                    f"AUTOPILOT: promoting to LIVE — {wr:.1%} over {len(window)} "
                                    f"verified bets, PnL {pnl:+.2f}, wallet ${wallet_usd:.2f}"
                                )
                                await set_mode("live")
                                ap["last_promote_ts"] = now.isoformat()
                                _save_state(ap)
                                await broadcast("system_event", {
                                    "icon": "🚀",
                                    "text": (
                                        f"PILOTO AUTOMÁTICO: pasando a DINERO REAL — el sistema sostuvo "
                                        f"{wr:.0%} de aciertos en {len(window)} apuestas verificadas "
                                        f"(PnL {pnl:+.0f}). Límites activos: máx "
                                        f"{settings.max_position_pct:.0%}/apuesta, tope ${settings.max_trade_usdc_live:.0f}"
                                    ),
                                    "color": "var(--red)",
                                })
                    else:
                        # ---- consider DEMOTION ----
                        # Judge the LIVE stint on its own rounds only: the
                        # first deployment demoted 15 minutes after promoting
                        # because the 30-bet window was still full of OLDER
                        # PAPER rounds. Only rounds after the promotion count,
                        # and at least 15 of them before a verdict.
                        last_promote = ap.get("last_promote_ts", "")
                        stint = [r for r in rows if r.get("ts", "") >= last_promote] if last_promote else rows
                        window = stint[-settings.autopilot_demote_window:]
                        if len(window) >= max(15, settings.autopilot_demote_window // 2):
                            wins = sum(1 for r in window if r.get("won"))
                            wr = wins / len(window)
                            if wr < settings.autopilot_demote_win_rate:
                                logger.warning(
                                    f"AUTOPILOT: demoting to PAPER — recent win rate {wr:.1%} "
                                    f"below {settings.autopilot_demote_win_rate:.0%}"
                                )
                                await set_mode("paper")
                                ap["cooldown_until"] = (
                                    now + timedelta(hours=settings.autopilot_cooldown_hours)
                                ).isoformat()
                                _save_state(ap)
                                await broadcast("system_event", {
                                    "icon": "🛬",
                                    "text": (
                                        f"PILOTO AUTOMÁTICO: volviendo a PRÁCTICA — los aciertos recientes "
                                        f"cayeron a {wr:.0%} (umbral {settings.autopilot_demote_win_rate:.0%}). "
                                        f"Reintento posible en {settings.autopilot_cooldown_hours:.0f}h si la evidencia vuelve"
                                    ),
                                    "color": "var(--orange)",
                                })
            except Exception as e:
                logger.warning(f"Autopilot loop error: {e}")
            await asyncio.sleep(300)

    async def _periodic_eval_loop(self) -> None:
        """Re-evaluate signals every 5s so the dashboard stays alive even
        without a new closed candle. Won't fire if already in a position or CB
        active. 5s (was 10s) is safe now that the pipeline is pure math
        (features + XGBoost, ~milliseconds — the old LLM calls took 3-7s);
        it doubles both reaction speed and labeled training rows per slot."""
        await asyncio.sleep(5)  # warm-up delay
        while self._running:
            try:
                from .api.server import _state as _srv_state
                cb_active = _srv_state.get("system_status") == "CIRCUIT_BREAKER"
                if (
                    not cb_active
                    and self._current_market
                    and self._current_market.is_tradeable
                    and not self._in_position
                    and len(self._candle_buffer) >= 30
                ):
                    await self._evaluate_and_trade()
            except Exception as e:
                logger.debug(f"Periodic eval error: {e}")
            await asyncio.sleep(5)

    async def _heartbeat(self) -> None:
        while self._running:
            try:
                self._sync_stats()
                # Never clobber CIRCUIT_BREAKER — this loop runs every 1s and
                # was unconditionally resetting the status back to RUNNING,
                # which silently undid the circuit breaker within ~1 second
                # of it tripping. It only clears via _on_mode_change (a real
                # session reset) or a fresh drawdown check that passes.
                from .api.server import _state as _srv_state
                if _srv_state.get("system_status") != "CIRCUIT_BREAKER":
                    update_state(
                        "system_status",
                        "PAUSED" if _srv_state.get("trading_paused") else "RUNNING",
                    )
                await broadcast("heartbeat", {
                    "ts": datetime.now(tz=timezone.utc).isoformat(),
                    "stats": self._stats.model_dump(),
                    "in_position": self._in_position,
                    "market_seconds_remaining": (
                        self._current_market.seconds_remaining
                        if self._current_market else 0
                    ),
                })
            except Exception as e:
                logger.debug(f"Heartbeat error: {e}")
            await asyncio.sleep(1)
