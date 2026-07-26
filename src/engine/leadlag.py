"""
Lead-Lag engine — the mechanical mispricing detector (Phase 1 of the
multi-strategy plan). It does NOT predict the future: it computes the
mathematically-fair probability that the slot closes "Up" given how far BTC
has ALREADY moved from the price-to-beat, how much time is left, and the
current volatility — then compares that fair value to what Polymarket charges.
When BTC has jumped but the YES price hasn't caught up yet, the gap is a real,
structural edge (not a statistical guess).

Fair value model (Brownian diffusion, the standard for this):
    move      = current_price - price_to_beat
    horizon_σ = per-second σ * sqrt(seconds_remaining)
    z         = move / horizon_σ
    P(up)     = Φ(z)          # normal CDF — prob the drift-less path ends >= open

If P(up) diverges from the market's implied YES by more than the trading cost,
we have a lead-lag signal. Output is an MLSignal so it flows through the exact
same build_final_signal / Kelly / execution path as the XGBoost engine — and is
tagged so its edge is measured SEPARATELY (attribution).
"""
import math
from datetime import datetime, timezone

from ..models import TechnicalFeatures, MLSignal, PolyMarket


def _norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


class LeadLagEngine:
    def __init__(self, min_edge: float = 0.06) -> None:
        # Slightly higher bar than the ML edge floor: lead-lag only pays when
        # the market is genuinely slow, and we don't want to chase noise near
        # the fair line. Tunable; measured separately in Phase 1.
        self._min_edge = min_edge

    def signal(
        self,
        features: TechnicalFeatures,
        market: PolyMarket,
        current_price: float | None,
        price_to_beat: float | None,
        seconds_remaining: float | None,
    ) -> MLSignal:
        now = datetime.now(tz=timezone.utc)
        skip = MLSignal(timestamp=now, direction="SKIP", probability=0.5,
                        model_version="leadlag_v1", top_features=["lead_lag"])

        if not current_price or not price_to_beat or not seconds_remaining or seconds_remaining <= 0:
            return skip

        # Per-second volatility from the realized 1m vol (rvol_5m_pct is the std
        # of the last five 1-minute % returns). Convert to per-second σ in price
        # units: %/min → fraction → per-second → dollars.
        rvol_pct_per_min = max(features.rvol_5m_pct, 1e-4)   # avoid /0
        sigma_per_sec = (rvol_pct_per_min / 100.0) * current_price / math.sqrt(60.0)
        horizon_sigma = sigma_per_sec * math.sqrt(seconds_remaining)
        if horizon_sigma <= 0:
            return skip

        move = current_price - price_to_beat
        z = move / horizon_sigma
        fair_p_up = _norm_cdf(z)

        # Market-implied probabilities (what Polymarket charges each side)
        yes = float(market.yes_price)
        no = float(market.no_price)

        edge_up = fair_p_up - yes           # fair P(up) vs cost of YES
        edge_down = (1.0 - fair_p_up) - no  # fair P(down) vs cost of NO

        # Only fire when the mispricing clears the bar AND the direction agrees
        # with where BTC has actually moved (don't fade a real move).
        if edge_up >= self._min_edge and move > 0:
            return MLSignal(timestamp=now, direction="UP", probability=fair_p_up,
                            model_version="leadlag_v1", top_features=["lead_lag"])
        if edge_down >= self._min_edge and move < 0:
            return MLSignal(timestamp=now, direction="DOWN", probability=1.0 - fair_p_up,
                            model_version="leadlag_v1", top_features=["lead_lag"])
        return skip
