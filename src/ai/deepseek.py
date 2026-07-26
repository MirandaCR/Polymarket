import asyncio
import json
import time
from datetime import datetime, timezone
from typing import Literal
from loguru import logger
from openai import AsyncOpenAI
from ..config import settings
from ..models import TechnicalFeatures, GraphSignal, MLSignal, LLMContext, DeepSeekReasoning


SYSTEM_PROMPT = """You are a quantitative crypto trading analyst.
You analyze BTC 5-minute market signals for Polymarket binary prediction markets (UP/DOWN).
Always respond with valid JSON matching the exact schema requested. No markdown, no extra text."""


def _build_prompt(
    features: TechnicalFeatures,
    graph: GraphSignal,
    ml: MLSignal,
    context: LLMContext,
    market_implied_prob: float,
    model_name: str,
) -> str:
    headlines = "\n".join(f"- [{h.sentiment}] {h.title}" for h in context.headlines[:5])
    return f"""Analyze this BTC 5-minute trading opportunity for Polymarket.

=== TECHNICAL SIGNALS ===
RSI(14): {features.rsi_14:.1f}
MACD hist: {features.macd_hist:.4f} ({'bullish' if features.macd_hist > 0 else 'bearish'})
Price vs VWAP: {features.price_vs_vwap_pct:+.2f}%
Volume ratio: {features.volume_ratio:.2f}x avg
OB imbalance: {features.ob_imbalance:+.3f} (pos=bid heavy)
BB position: {features.bb_position:.2f} (0=lower band, 1=upper band)

=== GRAPH SIGNAL ===
Node class: {graph.node_class}
Edge score: {graph.edge_score:+.3f}
Confidence: {graph.confidence:.2f}
Bull paths: {graph.bull_paths} | Bear paths: {graph.bear_paths}
Convergence: {graph.convergence:.2f}

=== ML MODEL OUTPUT ===
Direction: {ml.direction}
Probability: {ml.probability:.3f}
Top features: {', '.join(ml.top_features)}

=== MARKET CONTEXT ===
Polymarket implied UP prob: {market_implied_prob:.3f}
Fear & Greed Index: {context.fear_greed_index} ({context.fear_greed_label})
News sentiment: {context.news_sentiment_score:+.2f}
Recent headlines:
{headlines if headlines else "No recent headlines"}

=== YOUR TASK ===
Decide if the technical signals + context justify entering a position.
Consider: does our estimated probability have significant edge over {market_implied_prob:.2f}?

Respond ONLY with this JSON:
{{
  "direction": "UP" | "DOWN" | "SKIP",
  "confidence_multiplier": <float 0.5-1.5>,
  "reasoning": "<concise chain-of-thought under 200 words>"
}}"""


class DeepSeekAgent:
    def __init__(self) -> None:
        self._client: AsyncOpenAI | None = None
        self._init_client()

    def _init_client(self) -> None:
        if not settings.deepseek_api_key:
            logger.warning("No DEEPSEEK_API_KEY — AI reasoning will use mock responses")
            return
        self._client = AsyncOpenAI(
            api_key=settings.deepseek_api_key,
            base_url="https://api.deepseek.com/v1",
        )
        logger.success("DeepSeek client initialized")

    async def fast_signal(
        self,
        features: TechnicalFeatures,
        graph: GraphSignal,
        ml: MLSignal,
        context: LLMContext,
        market_implied_prob: float,
    ) -> DeepSeekReasoning:
        return await self._call(
            model="deepseek-chat",
            features=features,
            graph=graph,
            ml=ml,
            context=context,
            market_implied_prob=market_implied_prob,
        )

    async def deep_reasoning(
        self,
        features: TechnicalFeatures,
        graph: GraphSignal,
        ml: MLSignal,
        context: LLMContext,
        market_implied_prob: float,
    ) -> DeepSeekReasoning:
        return await self._call(
            model="deepseek-reasoner",
            features=features,
            graph=graph,
            ml=ml,
            context=context,
            market_implied_prob=market_implied_prob,
        )

    async def _call(
        self,
        model: Literal["deepseek-chat", "deepseek-reasoner"],
        features: TechnicalFeatures,
        graph: GraphSignal,
        ml: MLSignal,
        context: LLMContext,
        market_implied_prob: float,
    ) -> DeepSeekReasoning:
        if self._client is None:
            return self._mock_response(model, ml, reason="no API key configured")

        prompt = _build_prompt(features, graph, ml, context, market_implied_prob, model)
        t0 = time.monotonic()
        try:
            # deepseek-reasoner (R1) does NOT support response_format=json_object
            # It uses chain-of-thought; JSON is parsed from the text output instead
            kwargs: dict = dict(
                model=model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.1,
                max_tokens=512,
            )
            if model == "deepseek-chat":
                kwargs["response_format"] = {"type": "json_object"}

            resp = await asyncio.wait_for(
                self._client.chat.completions.create(**kwargs),
                timeout=15.0 if model == "deepseek-reasoner" else 5.0,
            )
            latency_ms = int((time.monotonic() - t0) * 1000)
            raw = resp.choices[0].message.content or "{}"
            # R1 may embed JSON inside markdown code fences — extract it
            if "```" in raw:
                import re
                m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
                raw = m.group(1) if m else raw
            parsed = json.loads(raw)

            logger.success(f"DeepSeek {model} responded in {latency_ms}ms ({resp.usage.total_tokens if resp.usage else 0} tok)")
            return DeepSeekReasoning(
                timestamp=datetime.now(tz=timezone.utc),
                model=model,
                direction=parsed.get("direction", "SKIP"),
                confidence_multiplier=float(parsed.get("confidence_multiplier", 1.0)),
                reasoning=parsed.get("reasoning", ""),
                tokens_used=resp.usage.total_tokens if resp.usage else 0,
                latency_ms=latency_ms,
            )
        except Exception as e:
            err_str = f"{type(e).__name__}: {e}"
            logger.warning(f"DeepSeek {model} call failed ({err_str}) — using mock")
            return self._mock_response(model, ml, reason=err_str)

    def _mock_response(
        self,
        model: Literal["deepseek-chat", "deepseek-reasoner"],
        ml: MLSignal,
        reason: str = "unknown",
    ) -> DeepSeekReasoning:
        # Strip long auth/JSON errors — just show the root cause
        if "AuthenticationError" in reason or "authentication_error" in reason or "401" in reason:
            short_reason = "invalid API key — set DEEPSEEK_API_KEY in .env"
        elif "timeout" in reason.lower():
            short_reason = "API timeout"
        elif "no API key" in reason:
            short_reason = "no API key configured"
        else:
            short_reason = reason[:80]

        direction_label = "⬆ UP" if ml.direction == "UP" else "⬇ DOWN" if ml.direction == "DOWN" else "— SKIP"
        reasoning = (
            f"[MOCK MODE · {short_reason}]\n"
            f"Using ML heuristic signal: {direction_label} at {ml.probability:.0%} confidence.\n"
            f"Top features: {', '.join(ml.top_features[:3])}."
        )
        return DeepSeekReasoning(
            timestamp=datetime.now(tz=timezone.utc),
            model=model,
            direction=ml.direction,
            confidence_multiplier=1.0,
            reasoning=reasoning,
            tokens_used=0,
            latency_ms=0,
        )
