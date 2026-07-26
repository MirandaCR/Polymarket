from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field
from typing import Literal


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # DeepSeek
    deepseek_api_key: str = Field(default="")

    # Polymarket
    wallet_private_key: str = Field(default="")
    wallet_address: str = Field(default="")
    polymarket_api_key: str = Field(default="")
    polymarket_api_secret: str = Field(default="")
    polymarket_api_passphrase: str = Field(default="")
    # Polymarket account architecture: 0=EOA (funds held directly by the signing key),
    # 1=POLY_PROXY (email/Magic-link accounts — funds held in a separate proxy wallet,
    # the address you see in the Polymarket UI), 2=POLY_GNOSIS_SAFE (browser-wallet
    # accounts). Most accounts are proxy-based — default matches that.
    polymarket_signature_type: int = Field(default=1)

    # External
    newsapi_key: str = Field(default="")
    polygon_rpc_url: str = Field(default="https://polygon-rpc.com")

    # Trading
    trading_mode: Literal["paper", "live"] = Field(default="paper")
    # Position cap is a FRACTION of the current bankroll, not a fixed dollar
    # amount — this is what lets the account compound. A fixed $ cap (the old
    # behavior) stalls growth: if the bankroll grows from $45 to $500, a $10
    # cap keeps every trade tiny relative to the account forever. At 10% of
    # bankroll, position size scales up automatically as the account grows
    # (and shrinks automatically after a drawdown — self-correcting risk).
    max_position_pct: float = Field(default=0.10)
    # Absolute floor regardless of bankroll size — below this Polymarket's
    # own $1 marketable-order minimum makes the trade impossible anyway.
    min_trade_usdc: float = Field(default=1.0)
    min_edge_threshold: float = Field(default=0.05)   # required edge AFTER fees
    max_session_drawdown_pct: float = Field(default=0.15)
    paper_bankroll: float = Field(default=100.0)       # virtual bankroll for paper mode
    # FALLBACKS ONLY — real values are read per-market from the Gamma API
    # (feeSchedule.rate, orderMinSize, orderPriceMinTickSize). These apply only
    # when the API omits the field.
    taker_fee_rate: float = Field(default=0.07)
    min_order_shares: float = Field(default=5.0)
    # Execution style:
    #  taker — market orders (FOK), fills instantly, pays taker fee (~7% on BTC 5m)
    #  maker — limit orders joining/improving the bid, pays NO fee (earns rebate),
    #          but may not fill; unfilled orders are cancelled after maker_timeout_sec
    execution_style: Literal["taker", "maker"] = Field(default="maker")
    maker_timeout_sec: float = Field(default=45.0)
    # Heuristic ML sensitivity: |score| must exceed this to call UP/DOWN instead
    # of SKIP. Lower = more signals but weaker/noisier; higher = fewer, stronger.
    # Ignored once models/xgb_btc5m.json exists (trained model takes over).
    ml_heuristic_threshold: float = Field(default=0.25)
    # Don't OPEN new positions with less than this many seconds left in the
    # slot — a 50c entry with <90s left is near-pure coinflip minus costs
    # (audit: 13 of 101 real fills happened in the final minute).
    min_execution_seconds: float = Field(default=90.0)
    # LIVE ONLY: absolute dollar ceiling per single bet, enforced at execution
    # time against the CURRENT real bankroll — independent of any percentage.
    # Added after a mode-switch race sized a real $18.31 order off the stale
    # $128 paper bankroll while the wallet held $24.95 (62% of real money on
    # one 5-minute coinflip). Adjustable from the dashboard.
    max_trade_usdc_live: float = Field(default=5.0)
    # AUTOPILOT: hands-free paper↔live switching on hard evidence.
    # Promote to LIVE only when the last `promote_min_bets` resolved bets
    # (under bulletproof measurement) sustain >= promote_win_rate AND positive
    # PnL AND the wallet holds at least min_wallet. Demote back to PAPER when
    # the recent `demote_window` bets drop below demote_win_rate (or the live
    # circuit breaker trips). After ANY switch to paper, wait cooldown_hours
    # before promoting again — no flip-flopping.
    # Default OFF after the measurement-corruption discovery (2026-07-23): the
    # clean-label model must prove itself on HONESTLY-measured paper bets before
    # any auto-promotion to real money. User re-enables consciously.
    autopilot_enabled: bool = Field(default=False)
    autopilot_promote_win_rate: float = Field(default=0.57)
    autopilot_promote_min_bets: int = Field(default=150)
    autopilot_demote_win_rate: float = Field(default=0.50)
    autopilot_demote_window: int = Field(default=30)
    autopilot_cooldown_hours: float = Field(default=6.0)
    autopilot_min_wallet_usdc: float = Field(default=15.0)
    # REGIME FILTER: don't open positions in a dead market. If realized vol
    # (std of the last five 1m returns) is below this %, the expected move is
    # smaller than the spread+fees — any "edge" is noise. 0.01% ≈ BTC moving
    # under ~$6/min on a $64k price.
    min_rvol_regime_pct: float = Field(default=0.01)
    # Lead-lag engine: computed and shown always, but only PLACES bets when
    # this is True. Default False — the honest verification (real wallet lost
    # money while resolutions falsely declared +$900 at a fake 68% win rate)
    # showed it has ~51% real edge = coinflip. It stays observe-only until it
    # proves a real edge in paper under the fixed (Binance-anchored) measurement.
    leadlag_execute: bool = Field(default=False)
    # Automatic retraining: the orchestrator retrains the XGBoost model in the
    # background once at least this many NEW labeled rows have accumulated
    # since the last (re)train attempt, checking every retrain_check_minutes.
    # A new model only replaces the old one if it passes the multi-fold
    # walk-forward validation (must beat baseline in the majority of folds).
    retrain_min_new_rows: int = Field(default=250)
    retrain_check_minutes: int = Field(default=30)

    # App
    api_port: int = Field(default=8000)
    log_level: str = Field(default="INFO")

    @property
    def is_live(self) -> bool:
        return self.trading_mode == "live"


settings = Settings()
