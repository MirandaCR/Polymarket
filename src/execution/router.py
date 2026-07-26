import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal
from loguru import logger
from ..config import settings
from ..models import FinalSignal, TradeOrder, TradeResult, PolyMarket, MLSignal


MIN_LIQUIDITY = Decimal("50")
MAX_SPREAD_PCT = 0.05


def _kelly(edge: float, odds: float = 1.0, max_fraction: float = 0.25) -> float:
    """HALF-Kelly: full Kelly assumes the probability estimate is exact; ours
    carries estimation error, and overbetting an overestimated edge is ruinous
    (the classic result: betting 2x true Kelly has zero long-run growth).
    Half-Kelly keeps ~75% of the growth rate at half the variance — the
    standard professional compromise."""
    if edge <= 0 or odds <= 0:
        return 0.0
    kelly = 0.5 * (edge / odds)
    return min(kelly, max_fraction)


def build_final_signal(
    ml: MLSignal,
    market: PolyMarket,
    bankroll: Decimal,
) -> FinalSignal:
    """PURELY QUANTITATIVE decision: model probability vs market-implied
    probability, minus fees, sized by half-Kelly. The old consensus vote
    (graph module + DeepSeek V3/R1 LLM opinions, with an arbitrary
    confidence multiplier) was removed: the LLM re-processed the same 9
    indicators the model already saw — no new information, 3-7s latency,
    non-deterministic output — and the graph signal was an autocorrelation
    summary. Every input to this decision is now measurable and testable."""
    direction: Literal["UP", "DOWN", "SKIP"] = ml.direction

    if direction == "SKIP":
        return FinalSignal(
            timestamp=datetime.now(tz=timezone.utc),
            direction="SKIP",
            edge=0.0,
            estimated_probability=0.5,
            implied_probability=float(market.yes_price),
            kelly_fraction=0.0,
            usdc_amount=Decimal("0"),
            ml_signal=ml,
        )

    # Estimated probability — straight from the model, no multipliers
    base_prob = ml.probability
    if direction == "DOWN":
        implied = float(market.no_price)
    else:
        implied = float(market.yes_price)

    # Polymarket crypto_fees_v2: taker fee = rate × min(p, 1-p) per share.
    # Expressed per unit of stake at entry price p that's rate × min(p,1-p) / p
    # of the amount wagered — near p=0.5 it's ~6-7% of stake. Edge must clear
    # this or the strategy loses money even when the direction call is right.
    # Fee rate comes from the market itself (Gamma feeSchedule) — maker-style
    # execution pays no taker fee, so only price in the fee when taking.
    fee_rate = market.taker_fee_rate if settings.execution_style == "taker" else 0.0
    fee_per_share = fee_rate * min(implied, 1.0 - implied)
    fee_cost = fee_per_share / implied if implied > 0 else 0.0
    edge = base_prob - implied - fee_cost

    if edge < settings.min_edge_threshold:
        return FinalSignal(
            timestamp=datetime.now(tz=timezone.utc),
            direction="SKIP",
            edge=edge,
            estimated_probability=base_prob,
            implied_probability=implied,
            kelly_fraction=0.0,
            usdc_amount=Decimal("0"),
            ml_signal=ml,
        )

    # Position sizing: half-Kelly of the current bankroll. The user-adjustable
    # max_position_pct cap applies ONLY in live mode (real money deserves a
    # hard ceiling); paper mode runs uncapped Kelly so the practice results
    # reflect the strategy's true sizing behavior.
    kelly = _kelly(edge)
    amount = bankroll * Decimal(str(kelly))
    if settings.is_live:
        amount = min(amount, bankroll * Decimal(str(settings.max_position_pct)))
    amount = amount.quantize(Decimal("0.01"))

    # CLOB rejects orders below THREE independent minimums:
    # 1. orderMinSize shares (per-market value from Gamma)
    # 2. $1 notional for any marketable order (server-enforced, not in Gamma metadata —
    #    confirmed via a live 400: "invalid amount for a marketable BUY order")
    # 3. MIN_TRADE_USDC — configurable floor, defaults to $1 (same as #2)
    # Below any of these, SKIP rather than send an order that will bounce.
    min_shares = market.min_order_shares or settings.min_order_shares
    min_amount = max(
        Decimal(str(min_shares)) * (Decimal(str(implied)) + Decimal("0.02")),
        Decimal(str(settings.min_trade_usdc)),
    )
    if amount < min_amount:
        # SMALL-ACCOUNT BUMP: with a small bankroll, Kelly's ideal size can
        # fall below the exchange minimum on every single signal (seen live:
        # $11 bankroll → Kelly ~$1.86 vs $2.60 minimum → the bot never traded
        # at all). If the exchange minimum still fits inside the user's
        # per-bet risk ceiling (max_position_pct in live, 25% in paper),
        # round the order UP to the minimum instead of skipping forever.
        bump_ceiling = bankroll * Decimal(str(
            settings.max_position_pct if settings.is_live else 0.25
        ))
        if min_amount <= bump_ceiling:
            amount = min_amount.quantize(Decimal("0.01"))
        else:
            return FinalSignal(
                timestamp=datetime.now(tz=timezone.utc),
                direction="SKIP",
                edge=edge,
                estimated_probability=base_prob,
                implied_probability=implied,
                kelly_fraction=0.0,
                usdc_amount=Decimal("0"),
                ml_signal=ml,
            )

    return FinalSignal(
        timestamp=datetime.now(tz=timezone.utc),
        direction=direction,
        edge=edge,
        estimated_probability=base_prob,
        implied_probability=implied,
        kelly_fraction=kelly,
        usdc_amount=amount,
        ml_signal=ml,
    )


class OrderRouter:
    def __init__(self) -> None:
        self._poly_client = None
        self._init_poly()

    def _init_poly(self) -> None:
        """(Re)connect to the Polymarket CLOB. Safe to call repeatedly — e.g.
        the dashboard's LIVE/PAPER toggle switches settings.trading_mode at
        runtime without restarting the process, so execute() calls this lazily
        whenever it's live but the client hasn't been built yet."""
        if not settings.is_live:
            return
        if self._poly_client is not None:
            return
        if not (settings.wallet_private_key and settings.polymarket_api_key
                and settings.polymarket_api_secret and settings.polymarket_api_passphrase):
            logger.error(
                "LIVE mode requires WALLET_PRIVATE_KEY + POLYMARKET_API_KEY/SECRET/PASSPHRASE "
                "in .env — trades will fall back to paper until configured"
            )
            return
        try:
            from py_clob_client_v2.client import ClobClient
            from py_clob_client_v2.clob_types import ApiCreds
            creds = ApiCreds(
                api_key=settings.polymarket_api_key,
                api_secret=settings.polymarket_api_secret,
                api_passphrase=settings.polymarket_api_passphrase,
            )
            self._poly_client = ClobClient(
                host="https://clob.polymarket.com",
                chain_id=137,
                key=settings.wallet_private_key,  # NOTE: kwarg is `key`, not `private_key`
                creds=creds,
                # Polymarket funds live in a proxy wallet (the address shown in the
                # Polymarket UI), not the raw EOA derived from the private key.
                # Without these, orders/balance reads target the wrong (empty) account.
                signature_type=settings.polymarket_signature_type,
                funder=settings.wallet_address,
            )
            logger.success(
                f"OrderRouter connected to Polymarket CLOB (LIVE) — "
                f"funder={settings.wallet_address[:6]}…{settings.wallet_address[-4:]} "
                f"sig_type={settings.polymarket_signature_type}"
            )
        except Exception as e:
            logger.error(f"OrderRouter CLOB init failed: {e} — falling back to paper")
            self._poly_client = None

    async def execute(self, signal: FinalSignal, market: PolyMarket) -> TradeResult:
        if signal.direction == "SKIP" or signal.usdc_amount <= 0:
            raise ValueError("Cannot execute SKIP signal")

        side: Literal["YES", "NO"] = "YES" if signal.direction == "UP" else "NO"
        max_price = market.yes_price if side == "YES" else market.no_price
        slippage = Decimal("0.02")
        max_price = min(Decimal("0.99"), max_price + slippage)
        token_id = market.yes_token_id if side == "YES" else market.no_token_id

        order = TradeOrder(
            market_id=market.market_id,
            token_id=token_id,
            side=side,
            amount_usdc=signal.usdc_amount,
            max_price=max_price,
            signal_ref=signal,
        )

        # Lazy (re)connect — handles the dashboard toggling paper→live without a restart
        if settings.is_live:
            self._init_poly()
            if self._poly_client is None:
                logger.error(
                    "LIVE BLOCKED: CLOB client not connected (credentials/signature_type) "
                    "— executing as paper. Run GET /live-check to diagnose."
                )

        if not settings.is_live or self._poly_client is None:
            return self._paper_execute(order)

        if not order.token_id:
            logger.error(
                f"No CLOB token_id for market {order.market_id} — cannot place live order "
                f"(mock market or Gamma response missing clobTokenIds). Falling back to paper."
            )
            return self._paper_execute(order)

        return await self._live_execute(order, market)

    def _paper_execute(self, order: TradeOrder) -> TradeResult:
        # Fill at the ACTUAL market price, not max_price (market + 2c slippage
        # buffer). max_price exists as a live-order protection cap; using it as
        # the simulated fill price distorted every paper entry by 2 cents.
        # Paper realism now comes from the resolution side instead: paper
        # positions always carry the taker fee (see orchestrator), a
        # conservative bound for maker adverse-selection that paper can't model.
        fill_price = Decimal(str(order.signal_ref.implied_probability)).quantize(Decimal("0.001"))
        if fill_price <= 0:
            fill_price = order.max_price
        logger.info(
            f"[PAPER] {order.side} ${order.amount_usdc} on {order.market_id} "
            f"@ {fill_price}"
        )
        return TradeResult(
            order_id=f"paper_{uuid.uuid4().hex[:8]}",
            tx_hash="",
            market_id=order.market_id,
            side=order.side,
            filled_amount=order.amount_usdc,
            avg_price=fill_price,
            status="paper",
            timestamp=datetime.now(tz=timezone.utc),
        )

    async def _live_execute(self, order: TradeOrder, market: PolyMarket) -> TradeResult:
        if settings.execution_style == "maker":
            return await self._live_execute_maker(order, market)
        return await self._live_execute_taker(order)

    async def _live_execute_taker(self, order: TradeOrder) -> TradeResult:
        try:
            from py_clob_client_v2.clob_types import MarketOrderArgs, OrderType
            import asyncio
            # FAK (Fill-And-Kill), NOT FOK. FOK demands the ENTIRE size fill at
            # once or the exchange kills it — with thin depth at a single price
            # level that fails ("FOK orders are fully filled or killed", the
            # live error). FAK takes whatever is available right now and
            # cancels the rest, so a partial fill counts as a position instead
            # of a rejected order.
            args = MarketOrderArgs(
                token_id=order.token_id,
                amount=float(order.amount_usdc),
                price=float(order.max_price),
                side="BUY",  # we only ever buy the outcome token, never sell
                order_type=OrderType.FAK,
            )
            # CLOB client is synchronous — run in thread pool to avoid blocking event loop
            loop = asyncio.get_running_loop()

            def _place_order():
                built = self._poly_client.create_market_order(args)
                return self._poly_client.post_order(built, OrderType.FAK)

            resp = await loop.run_in_executor(None, _place_order)

            if not resp.get("success", True) or resp.get("errorMsg"):
                logger.error(f"Live taker order rejected: {resp}")
                return self._failed_result(order, "rejected")

            # FAK can legitimately fill nothing if the book emptied in the
            # milliseconds since we read it — that's "unfilled", not an error.
            # sizeFilled is in SHARES (CLOB convention); convert to USDC via the
            # fill price so bankroll accounting matches the maker path exactly.
            shares = Decimal(str(resp.get("sizeFilled") or 0))
            avg_price = Decimal(str(resp.get("avgFilledPrice") or order.max_price))
            filled_usdc = (shares * avg_price).quantize(Decimal("0.01"))
            if shares <= 0 or filled_usdc <= 0:
                logger.info("[TAKER] FAK filled nothing (book moved) — no position this slot")
                return self._failed_result(order, "unfilled")

            return TradeResult(
                order_id=resp.get("orderID", "unknown"),
                tx_hash=resp.get("transactionHash", ""),
                market_id=order.market_id,
                side=order.side,
                filled_amount=filled_usdc,
                avg_price=avg_price,
                status="filled" if filled_usdc >= order.amount_usdc * Decimal("0.995") else "partial",
                timestamp=datetime.now(tz=timezone.utc),
            )
        except Exception as e:
            # "no orders found to match" is NOT a failure — it's the FAK way of
            # saying the book was empty at our price (nobody to trade with).
            # Polymarket raises a 400 for it instead of returning empty, so it
            # lands here; classify as unfilled (no money moved, no position),
            # narrated as 🕳️ not ⚠️.
            msg = str(e).lower()
            if "no orders found" in msg or "partially filled or killed" in msg:
                logger.info("[TAKER] no liquidity at our price (FAK) — no position this slot")
                return self._failed_result(order, "unfilled")
            logger.error(f"Live taker execute failed: {e}")
            return self._failed_result(order, "failed")

    async def _live_execute_maker(self, order: TradeOrder, market: PolyMarket) -> TradeResult:
        """Post a limit BUY that rests on the book (no taker fee, maker rebate).
        Price: improve best bid by one tick without crossing the ask. If unfilled
        after maker_timeout_sec (or the slot is about to close), cancel."""
        try:
            from py_clob_client_v2.clob_types import OrderArgs, OrderType, OrderPayload
            import asyncio

            tick = Decimal(str(market.tick_size or 0.01))
            implied = order.max_price - Decimal("0.02")  # undo taker slippage buffer
            best_bid = Decimal(str(market.best_bid)) if market.best_bid is not None else implied - tick
            best_ask = Decimal(str(market.best_ask)) if market.best_ask is not None else implied + tick
            # Join or improve the bid, never cross into taker territory
            limit_price = min(best_bid + tick, best_ask - tick)
            limit_price = max(limit_price, tick)  # floor at one tick
            shares = float((order.amount_usdc / limit_price).quantize(Decimal("0.01")))

            loop = asyncio.get_running_loop()

            def _post():
                args = OrderArgs(
                    token_id=order.token_id,
                    price=float(limit_price),
                    size=shares,
                    side="BUY",
                )
                built = self._poly_client.create_order(args)
                return self._poly_client.post_order(built, OrderType.GTC)

            resp = await loop.run_in_executor(None, _post)
            if not resp.get("success", True) or resp.get("errorMsg"):
                logger.error(f"Maker order rejected: {resp}")
                return self._failed_result(order, "rejected")

            order_id = resp.get("orderID", "")
            logger.info(
                f"[MAKER] resting {order.side} {shares:.2f} shares @ {limit_price} "
                f"(bid={best_bid} ask={best_ask}) — waiting for fill"
            )

            # Poll fill status; cancel if unfilled before timeout or slot close
            deadline = min(
                settings.maker_timeout_sec,
                max(5.0, market.seconds_remaining - 20.0),
            )
            waited = 0.0
            matched = Decimal("0")
            while waited < deadline:
                await asyncio.sleep(2.0)
                waited += 2.0
                try:
                    od = await loop.run_in_executor(None, self._poly_client.get_order, order_id)
                    matched = Decimal(str(od.get("size_matched") or 0))
                    status = (od.get("status") or "").upper()
                    if status == "MATCHED" or (shares > 0 and matched >= Decimal(str(shares))):
                        break
                except Exception as e:
                    logger.debug(f"Maker fill poll error: {e}")

            filled_usdc = (matched * limit_price).quantize(Decimal("0.01"))
            fully_filled = shares > 0 and matched >= Decimal(str(shares)) * Decimal("0.999")

            if not fully_filled:
                try:
                    await loop.run_in_executor(
                        None, self._poly_client.cancel_order, OrderPayload(orderID=order_id)
                    )
                    logger.info(f"[MAKER] cancelled unfilled remainder of {order_id[:16]}…")
                except Exception as e:
                    logger.warning(f"Maker cancel failed (may have filled): {e}")

            if matched <= 0:
                # TAKER FALLBACK: in a 1-tick-wide book, a resting bid only
                # fills via adverse selection — observed live: 4 consecutive
                # signals with edge 0.06-0.24 expired unfilled at 0.50 while
                # the ask sat at 0.51. If the signal's edge still covers the
                # taker fee with room to spare, cross the spread instead of
                # giving the slot away.
                edge = float(order.signal_ref.edge)
                p = float(order.signal_ref.implied_probability)
                fee_cost = market.taker_fee_rate * min(p, 1 - p) / max(p, 0.02)
                edge_after_fee = edge - fee_cost
                if edge_after_fee >= settings.min_edge_threshold and market.seconds_remaining > 45:
                    logger.info(
                        f"[MAKER→TAKER] unfilled but edge {edge:+.2f} still covers the "
                        f"taker fee ({fee_cost:.2f}) — crossing the spread"
                    )
                    return await self._live_execute_taker(order)
                logger.info("[MAKER] order never filled — no position this slot")
                return self._failed_result(order, "unfilled")

            return TradeResult(
                order_id=order_id or f"maker_{uuid.uuid4().hex[:8]}",
                market_id=order.market_id,
                side=order.side,
                filled_amount=filled_usdc,
                avg_price=limit_price,
                status="filled" if fully_filled else "partial",
                timestamp=datetime.now(tz=timezone.utc),
            )
        except Exception as e:
            logger.error(f"Live maker execute failed: {e}")
            return self._failed_result(order, "failed")

    def _failed_result(self, order: TradeOrder, tag: str) -> TradeResult:
        status = tag if tag in ("unfilled", "rejected") else "failed"
        return TradeResult(
            order_id=f"{tag}_{uuid.uuid4().hex[:8]}",
            market_id=order.market_id,
            side=order.side,
            filled_amount=Decimal("0"),
            avg_price=Decimal("0"),
            status=status,  # type: ignore[arg-type]
            timestamp=datetime.now(tz=timezone.utc),
        )
