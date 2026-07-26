import { create } from 'zustand'

export interface SessionStats {
  session_start: string
  session_start_bankroll: string
  // total_pnl / realized_pnl are ALWAYS current_bankroll - session_start_bankroll
  // (a real, reconciled number — never an accumulated estimate that can drift
  // from what your account actually has).
  total_pnl: string
  realized_pnl: string
  // Diagnostic only: sum of what each resolved position was MODELED to be
  // worth. Can legitimately diverge from total_pnl in live mode (slippage,
  // partial fills, fee model imprecision) — shown separately, never as "the" PnL.
  estimated_pnl: string
  total_trades: number
  winning_trades: number
  skipped: number
  current_bankroll: string
  peak_bankroll: string
  win_rate: number
  drawdown_pct: number
  ev_per_trade: string
}

export interface TrainingStatus {
  labeled_rows: number
  min_required_rows: number
  progress_pct: number
  model_trained: boolean
  ml_mode: 'trained_xgboost' | 'heuristic_rules'
  ml_heuristic_threshold: number
  auto_retrain?: {
    enabled: boolean
    min_new_rows: number
    check_every_minutes: number
    rows_at_last_attempt: number
    last_attempt_ts: string | null
    last_result: string | null
    last_success_ts: string | null
  }
}

export interface LiveCheck {
  trading_mode: string
  execution_style: string
  credentials_present: boolean
  clob_client_connected: boolean
  bankroll_usdc: number
  bankroll_ok: boolean
  market_id: string | null
  market_is_real: boolean
  market_tradeable: boolean
  market_fee_rate: number | null
  min_edge_threshold: number
  circuit_breaker_active: boolean
  ready_for_live: boolean
}

export interface Candle {
  timestamp: string
  open: string
  high: string
  low: string
  close: string
  volume: string
}

export interface Trade {
  order_id: string
  market_id: string
  side: 'YES' | 'NO'
  filled_amount: string
  avg_price: string
  status: string
  timestamp: string
  pnl: string | null
}

export interface Signal {
  direction: 'UP' | 'DOWN' | 'SKIP'
  edge: number
  estimated_probability: number
  implied_probability: number
  kelly_fraction: number
  usdc_amount: string
  timestamp: string
}

// Quantitative decision rationale — replaced the old LLM prose feed. Every
// field is a measured number, not an opinion.
export interface Reasoning {
  ts: string
  market_id: string
  direction: 'UP' | 'DOWN' | 'SKIP'
  model_prob: number
  model_version: string
  engine?: 'modelo' | 'leadlag'  // which strategy decided
  ll_dir?: 'UP' | 'DOWN' | 'SKIP'
  implied_prob: number
  edge: number
  skip_reason: string | null
  drivers: {
    slot_move_pct: number
    secs_remaining: number
    mom_1m_pct: number
    rsi_14: number
    macd_hist: number
    ob_imbalance: number
    // v3-v5 microstructure signals (optional: older cached entries lack them)
    pm_book_imb?: number
    flow_imb_60s?: number
    rsi_14_1m?: number
  }
}

export interface Market {
  market_id: string
  question: string
  yes_price: string
  no_price: string
  closes_at: string
  liquidity_usdc: string
  seconds_remaining: number
  opening_btc_price: number | null
}

export interface GraphData {
  nodes: Array<{ id: number; score: number; implied_prob: number; rsi: number }>
  edges: Array<{ source: number; target: number; weight: number }>
}

export interface Features {
  timestamp: string
  rsi_14: number
  macd: number
  macd_signal: number
  macd_hist: number
  vwap: number
  price_vs_vwap_pct: number
  volume_ratio: number
  bb_position: number
  atr_pct: number
  ob_imbalance: number
}

export interface EvalEntry {
  ts: string
  direction: string
  edge: number
  estimated_prob: number
  implied_prob: number
  yes_price: number
  btc_price: number
  ml_dir: string
  ml_prob: number
  rsi: number
  macd_hist: number
}

// Quantitative pipeline: features → model → decision (graph/LLM steps removed)
export interface PipelineState {
  ts: string
  features: string
  ml: string
  final: string
}

export interface BTCTick {
  price: number
  change_24h: number
  change_pct_24h: number
  volume_24h: number
  high_24h: number
  low_24h: number
  ts: string
}

export interface Wallet {
  connected: boolean
  address: string
  usdce_balance: string
  usdc_balance: string
  matic_balance: string
  polymarket_balance: string
  total_usdc: string
}

export interface BankrollSnapshot {
  ts: string
  bankroll: number
  pnl: number
}

export interface TradeResolution {
  ts: string
  side: 'YES' | 'NO'
  won: boolean
  pnl: number
  btc_start: number
  btc_end: number
  amount: number
}

// Live narration of everything the system does, in plain language
export interface ActivityEntry {
  ts: string
  icon: string
  text: string
  color?: string
}

interface MirofishState {
  status: string
  stats: SessionStats | null
  candles: Candle[]
  trades: Trade[]
  signal: Signal | null
  reasoning: Reasoning[]
  market: Market | null
  graph: GraphData
  wallet: Wallet | null
  btcTick: BTCTick | null
  btcTickHistory: BTCTick[]
  features: Features | null
  evalHistory: EvalEntry[]
  pipelineState: PipelineState | null
  connected: boolean
  inPosition: boolean
  marketSecondsRemaining: number
  tradingMode: 'paper' | 'live'
  tradingPaused: boolean
  activity: ActivityEntry[]
  bankrollHistory: BankrollSnapshot[]
  tradeResolutions: TradeResolution[]
  trainingStatus: TrainingStatus | null
  liveCheck: LiveCheck | null

  setStatus: (s: string) => void
  setStats: (s: SessionStats) => void
  pushCandle: (c: Candle) => void
  pushTrade: (t: Trade) => void
  setSignal: (s: Signal) => void
  pushReasoning: (r: Reasoning) => void
  setMarket: (m: Market) => void
  setGraph: (g: GraphData) => void
  setWallet: (w: Wallet) => void
  pushBtcTick: (t: BTCTick) => void
  setFeatures: (f: Features) => void
  pushEval: (e: EvalEntry) => void
  setPipeline: (p: PipelineState) => void
  setConnected: (c: boolean) => void
  setCandles: (c: Candle[]) => void
  setTradingMode: (m: 'paper' | 'live') => void
  setTradingPaused: (p: boolean) => void
  pushActivity: (a: ActivityEntry) => void
  hydrateActivity: () => void
  pushBankrollSnapshot: (s: BankrollSnapshot) => void
  pushResolution: (r: TradeResolution) => void
  setHeartbeat: (data: { in_position: boolean; market_seconds_remaining: number; stats: SessionStats }) => void
  initState: (data: Record<string, unknown>) => void
  setTrainingStatus: (t: TrainingStatus) => void
  setLiveCheck: (l: LiveCheck) => void
}

export const useMirofishStore = create<MirofishState>((set) => ({
  status: 'CONNECTING',
  stats: null,
  candles: [],
  trades: [],
  signal: null,
  reasoning: [],
  market: null,
  graph: { nodes: [], edges: [] },
  wallet: null,
  btcTick: null,
  btcTickHistory: [],
  features: null,
  evalHistory: [],
  pipelineState: null,
  connected: false,
  inPosition: false,
  marketSecondsRemaining: 0,
  tradingMode: 'paper',
  tradingPaused: false,
  activity: [],
  bankrollHistory: [],
  tradeResolutions: [],
  trainingStatus: null,
  liveCheck: null,

  setStatus: (status) => set({ status }),
  setStats: (stats) => set({ stats }),
  pushCandle: (c) => set((s) => ({ candles: [...s.candles.slice(-99), c] })),
  pushTrade: (t) => set((s) => ({ trades: [t, ...s.trades.slice(0, 49)] })),
  setSignal: (signal) => set({ signal }),
  pushReasoning: (r) => set((s) => ({ reasoning: [r, ...s.reasoning.slice(0, 19)] })),
  setMarket: (market) => set({ market }),
  setGraph: (graph) => set({ graph }),
  setWallet: (wallet) => set({ wallet }),
  // 600 ticks ≈ several minutes of per-tick history — seeds the smooth
  // "PULSO EN VIVO" line on the TradingView chart after a page reload
  pushBtcTick: (t) => set((s) => ({
    btcTick: t,
    btcTickHistory: [...s.btcTickHistory.slice(-599), t],
  })),
  setFeatures: (features) => set({ features }),
  pushEval: (e) => set((s) => ({ evalHistory: [...s.evalHistory.slice(-99), e] })),
  setPipeline: (pipelineState) => set({ pipelineState }),
  setConnected: (connected) => set({ connected }),
  setCandles: (candles) => set({ candles }),
  setTradingMode: (tradingMode) => set({ tradingMode }),
  setTradingPaused: (tradingPaused) => set({ tradingPaused }),
  pushActivity: (a) => set((s) => {
    const activity = [a, ...s.activity.slice(0, 29)]
    // Persist so a page reload doesn't show "esperando eventos…" right after
    // things visibly happened (audit finding #7)
    try { localStorage.setItem('tidal_activity', JSON.stringify(activity)) } catch { /* quota/SSR */ }
    return { activity }
  }),
  // Called from a useEffect AFTER hydration — reading localStorage during the
  // initial render would make server and client HTML diverge (hydration error)
  hydrateActivity: () => set((s) => {
    if (s.activity.length) return s
    try {
      const saved = JSON.parse(localStorage.getItem('tidal_activity') || '[]')
      return Array.isArray(saved) && saved.length ? { activity: saved.slice(0, 30) } : s
    } catch { return s }
  }),
  pushBankrollSnapshot: (s) => set((st) => ({ bankrollHistory: [...st.bankrollHistory.slice(-499), s] })),
  pushResolution: (r) => set((st) => ({ tradeResolutions: [r, ...st.tradeResolutions.slice(0, 49)] })),
  setTrainingStatus: (trainingStatus) => set({ trainingStatus }),
  setLiveCheck: (liveCheck) => set({ liveCheck }),
  setHeartbeat: (data) => set({
    inPosition: data.in_position,
    marketSecondsRemaining: data.market_seconds_remaining,
    stats: data.stats,
  }),
  initState: (data) => set({
    status: (data.system_status as string) || 'RUNNING',
    stats: (data.session_stats as SessionStats) || null,
    candles: (data.candle_buffer as Candle[]) || [],
    trades: (data.trade_history as Trade[]) || [],
    signal: (data.last_signal as Signal) || null,
    reasoning: (data.reasoning_feed as Reasoning[]) || [],
    market: (data.current_market as Market) || null,
    graph: (data.graph_data as GraphData) || { nodes: [], edges: [] },
    wallet: (data.wallet as Wallet) || null,
    btcTick: (data.btc_tick as BTCTick) || null,
    btcTickHistory: (data.btc_tick_history as BTCTick[]) || [],
    features: (data.features as Features) || null,
    evalHistory: (data.eval_history as EvalEntry[]) || [],
    pipelineState: (data.pipeline_state as PipelineState) || null,
    tradingMode: (data.trading_mode as 'paper' | 'live') || 'paper',
    bankrollHistory: (data.bankroll_history as BankrollSnapshot[]) || [],
    tradeResolutions: (data.trade_resolutions as TradeResolution[]) || [],
  }),
}))
