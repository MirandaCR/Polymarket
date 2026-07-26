'use client'
import { useEffect, useState } from 'react'
import { useMirofishStore } from '@/lib/store'
import { InfoTooltip } from './InfoTooltip'

// "What is happening RIGHT NOW" — the panel a person with zero trading
// knowledge reads to understand the system, in plain sentences.
export function NowPanel() {
  const { market, btcTick, trades, tradeResolutions, reasoning, connected } = useMirofishStore()

  // Client-side ticking countdown (smooth, independent of WS cadence)
  const [secsLeft, setSecsLeft] = useState(0)
  useEffect(() => {
    const id = setInterval(() => {
      if (!market?.closes_at) { setSecsLeft(0); return }
      setSecsLeft(Math.max(0, (new Date(market.closes_at).getTime() - Date.now()) / 1000))
    }, 250)
    return () => clearInterval(id)
  }, [market?.closes_at])

  const yesPct = market ? Math.round(parseFloat(market.yes_price) * 100) : 50
  const noPct = market ? Math.round(parseFloat(market.no_price) * 100) : 50

  // Distance to the price-to-beat — the single most intuitive number
  const openPrice = market?.opening_btc_price ?? null
  const price = btcTick?.price ?? null
  const diff = openPrice && price ? price - openPrice : null

  // Current bet in play?
  const open = trades[0]
  const betInPlay = !!(open && market && open.market_id === market.market_id
    && ['paper', 'filled'].includes(open.status))

  // Plain-language status
  let statusIcon = '🔍'
  let statusTitle = 'Analizando el mercado…'
  let statusDetail = 'El sistema evalúa cada 5 segundos si hay una oportunidad clara.'
  if (!connected) {
    statusIcon = '📡'
    statusTitle = 'Sin conexión con el sistema'
    statusDetail = 'Reintentando conectar…'
  } else if (betInPlay && open) {
    const side = open.side === 'YES' ? 'SUBE' : 'BAJA'
    statusIcon = '🎯'
    statusTitle = `Apuesta en juego: $${parseFloat(open.filled_amount).toFixed(2)} a que ${side}`
    statusDetail = `Al terminar la cuenta regresiva sabremos si acertó. Si acierta, cada dólar apostado paga ~$${(1 / Math.max(0.05, parseFloat(open.avg_price))).toFixed(2)}.`
  } else if (reasoning[0]?.skip_reason) {
    statusIcon = '🛡️'
    statusTitle = 'Sin apuesta esta ronda'
    statusDetail = `El sistema prefirió no arriesgar: ${reasoning[0].skip_reason}. No apostar también es una decisión — solo entra cuando ve ventaja real.`
  }

  // Countdown ring geometry
  const frac = Math.min(1, secsLeft / 300)
  const R = 34
  const circ = 2 * Math.PI * R
  const mm = Math.floor(secsLeft / 60)
  const ss = Math.floor(secsLeft % 60)
  const urgent = secsLeft < 45

  return (
    <div className="panel">
      <div className="panel-header">
        <span className="flex items-center gap-1.5">
          ⚡ AHORA MISMO
          <InfoTooltip text="Qué está haciendo el sistema en este preciso momento, explicado en palabras simples." />
        </span>
        <span className="text-[var(--text-dim)] normal-case">ronda de 5 min</span>
      </div>

      <div className="flex items-center gap-3 px-3 pt-3">
        {/* Countdown ring */}
        <div className="relative flex-shrink-0" style={{ width: 84, height: 84 }}>
          <svg width="84" height="84" viewBox="0 0 84 84" className="-rotate-90">
            <circle cx="42" cy="42" r={R} fill="none" stroke="var(--border)" strokeWidth="5" />
            <circle
              cx="42" cy="42" r={R} fill="none"
              stroke={urgent ? 'var(--red)' : 'var(--cyan)'}
              strokeWidth="5" strokeLinecap="round"
              strokeDasharray={circ}
              strokeDashoffset={circ * (1 - frac)}
              style={{ transition: 'stroke-dashoffset 0.25s linear, stroke 0.3s' }}
            />
          </svg>
          <div className="absolute inset-0 flex flex-col items-center justify-center">
            <span className={`text-[17px] font-bold leading-none ${urgent ? 'text-[var(--red)]' : 'text-[var(--text)]'}`}>
              {mm}:{String(ss).padStart(2, '0')}
            </span>
            <span className="text-[7px] text-[var(--text-muted)] tracking-wider mt-0.5">TERMINA EN</span>
          </div>
        </div>

        {/* The question + market opinion */}
        <div className="flex-1 min-w-0">
          <div className="text-[10px] text-[var(--text)] font-bold leading-snug">
            ¿Bitcoin termina esta ronda por ENCIMA del precio a vencer?
          </div>
          <div className="flex gap-1.5 mt-2">
            <div className="flex-1 rounded border border-[var(--green)] bg-[rgba(195,232,141,0.08)] px-2 py-1 text-center">
              <div className="text-[8px] text-[var(--text-muted)]">SUBE</div>
              <div className="text-[15px] font-bold text-[var(--green)]">{yesPct}%</div>
            </div>
            <div className="flex-1 rounded border border-[var(--red)] bg-[rgba(240,113,120,0.08)] px-2 py-1 text-center">
              <div className="text-[8px] text-[var(--text-muted)]">BAJA</div>
              <div className="text-[15px] font-bold text-[var(--red)]">{noPct}%</div>
            </div>
          </div>
          <div className="text-[8px] text-[var(--text-muted)] mt-1 flex items-center gap-1">
            lo que opinan los apostadores en Polymarket
            <InfoTooltip text="Estos porcentajes son los precios reales del mercado de predicción: si SUBE vale 60%, la gente que apuesta ahí cree que hay ~60% de probabilidad de que Bitcoin suba esta ronda." />
          </div>
        </div>
      </div>

      {/* The BRAIN's own opinion vs the market — the single most important
          comparison in the whole app (we bet exactly when they disagree) */}
      {reasoning[0] && (
        <div className="mx-3 mt-2.5 rounded border border-[var(--border)] bg-[var(--bg-card2)] px-2.5 py-1.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[9px] text-[var(--text-muted)]">
              {reasoning[0].engine === 'leadlag' ? '⚡ Lead-lag ve:' : '🧠 El cerebro ve:'}{' '}
              {reasoning[0].direction === 'SKIP' ? (
                <b className="text-[11px] text-[var(--text-muted)]">SIN SEÑAL CLARA</b>
              ) : (
                <b className="text-[12px]" style={{ color: reasoning[0].direction === 'UP' ? 'var(--green)' : 'var(--red)' }}>
                  {reasoning[0].direction === 'UP' ? 'SUBE ▲' : 'BAJA ▼'}{' '}
                  {Math.round(reasoning[0].model_prob * 100)}%
                </b>
              )}
            </span>
            <span
              className="text-[9px] font-bold"
              style={{ color: reasoning[0].edge >= 0.05 ? 'var(--green)' : reasoning[0].edge > 0 ? 'var(--yellow)' : 'var(--text-muted)' }}
              title="Ventaja = lo que el cerebro cree menos lo que el mercado cobra. Solo se apuesta si supera el umbral (5%)."
            >
              ventaja {(reasoning[0].edge * 100).toFixed(1)}%
            </span>
          </div>
          <div className="text-[8.5px] text-[var(--text-dim)] mt-0.5 flex items-center gap-1">
            {reasoning[0].engine === 'leadlag'
              ? 'BTC ya se movió y Polymarket aún no lo repreció — ventaja mecánica'
              : 'se apuesta solo cuando el cerebro y el mercado difieren lo suficiente'}
            <InfoTooltip text="Dos estrategias compiten en cada ronda: el MODELO (predice dirección con IA entrenada) y LEAD-LAG (detecta cuando BTC ya se movió pero el mercado va retrasado en repreciar — ventaja mecánica, no predicción). Apuesta la que encuentre mayor ventaja real." />
          </div>
          {/* What the brain is SEEING right now — the v3-v5 signals in words */}
          {reasoning[0].drivers && (
            <div className="flex flex-wrap gap-x-3 gap-y-0.5 mt-1.5 pt-1.5 border-t border-[var(--border)] text-[8px] text-[var(--text-dim)]">
              {reasoning[0].drivers.pm_book_imb !== undefined && (
                <span title="Libro de órdenes de Polymarket: hacia qué lado están las paredes de dinero real (los 5 niveles más cercanos al precio)">
                  libro PM: <b style={{ color: reasoning[0].drivers.pm_book_imb >= 0 ? 'var(--green)' : 'var(--red)' }}>
                  {Math.abs(reasoning[0].drivers.pm_book_imb * 100).toFixed(0)}% {reasoning[0].drivers.pm_book_imb >= 0 ? 'compra' : 'vende'}</b>
                </span>
              )}
              {reasoning[0].drivers.flow_imb_60s !== undefined && (
                <span title="Flujo agresor en Binance (últimos 60s): quién está cruzando el spread para ejecutar YA">
                  flujo BTC: <b style={{ color: reasoning[0].drivers.flow_imb_60s >= 0 ? 'var(--green)' : 'var(--red)' }}>
                  {Math.abs(reasoning[0].drivers.flow_imb_60s * 100).toFixed(0)}% {reasoning[0].drivers.flow_imb_60s >= 0 ? 'compra' : 'vende'}</b>
                </span>
              )}
              {reasoning[0].drivers.rsi_14_1m !== undefined && (
                <span title="RSI del marco de 1 minuto (14 min de historia): >70 sobrecomprado, <30 sobrevendido">
                  RSI 1m: <b className="text-[var(--text)]">{reasoning[0].drivers.rsi_14_1m.toFixed(0)}</b>
                </span>
              )}
              <span title="Momentum de los últimos 60 segundos">
                mom 1m: <b style={{ color: reasoning[0].drivers.mom_1m_pct >= 0 ? 'var(--green)' : 'var(--red)' }}>
                {reasoning[0].drivers.mom_1m_pct >= 0 ? '+' : ''}{reasoning[0].drivers.mom_1m_pct.toFixed(2)}%</b>
              </span>
            </div>
          )}
        </div>
      )}

      {/* Distance to the price-to-beat — instantly readable */}
      <div className="mx-3 mt-2.5 rounded border border-[var(--border)] bg-[var(--bg-card2)] px-2.5 py-1.5">
        {openPrice && diff !== null ? (
          <div className="flex items-baseline justify-between gap-2">
            <span className="text-[9px] text-[var(--text-muted)]">
              BTC va{' '}
              <b className="text-[12px]" style={{ color: diff >= 0 ? 'var(--green)' : 'var(--red)' }}>
                ${Math.abs(diff).toFixed(0)} {diff >= 0 ? 'ARRIBA ▲' : 'ABAJO ▼'}
              </b>
              {' '}del precio a vencer
            </span>
            <span className="text-[9px] text-[var(--yellow)]" title="Precio que Bitcoin debe superar al cierre de la ronda">
              ⚑ ${openPrice.toLocaleString('en-US', { maximumFractionDigits: 0 })}
            </span>
          </div>
        ) : (
          <div className="text-[9px] text-[var(--text-muted)]">⚑ Esperando el precio a vencer de esta ronda…</div>
        )}
      </div>

      {/* Plain-language status */}
      <div className="mx-3 my-2.5 rounded border border-[var(--border)] px-2.5 py-2 animate-slide-in" key={statusTitle}>
        <div className="flex items-center gap-1.5 text-[10px] font-bold text-[var(--text)]">
          <span>{statusIcon}</span> {statusTitle}
        </div>
        <div className="text-[8.5px] text-[var(--text-muted)] mt-1 leading-relaxed">{statusDetail}</div>
      </div>

      {/* Last round outcome — quick feedback loop */}
      {tradeResolutions[0] && (
        <div className="mx-3 mb-2.5 flex items-center gap-2 text-[9px]">
          <span className="text-[var(--text-muted)]">Ronda anterior:</span>
          <span className="font-bold" style={{ color: tradeResolutions[0].won ? 'var(--green)' : 'var(--red)' }}>
            {tradeResolutions[0].won ? '✓ GANÓ' : '✗ PERDIÓ'}{' '}
            {tradeResolutions[0].pnl >= 0 ? '+' : '−'}${Math.abs(tradeResolutions[0].pnl).toFixed(2)}
          </span>
          <span className="text-[var(--text-dim)]">
            (apostó a {tradeResolutions[0].side === 'YES' ? 'SUBE' : 'BAJA'})
          </span>
        </div>
      )}
    </div>
  )
}
