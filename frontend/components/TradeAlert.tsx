'use client'
import { useEffect, useRef, useState } from 'react'
import { useMirofishStore, type Trade } from '@/lib/store'

type Outcome =
  | { ok: true; kind: 'filled' | 'partial' | 'paper'; label: string }
  | { ok: false; kind: 'unfilled' | 'rejected' | 'error'; label: string; detail: string }

// Classifies what actually happened — "NO" is a Polymarket outcome name
// (bet that BTC goes DOWN), not "it failed". Conflating the two in the UI
// text ("NO EXECUTED") reads as a failure in Spanish/English even when the
// trade filled successfully. This separates direction from status entirely.
function classify(trade: Trade): Outcome {
  if (trade.status === 'paper') return { ok: true, kind: 'paper', label: 'Simulado (paper)' }
  if (trade.status === 'filled') return { ok: true, kind: 'filled', label: 'Ejecutada' }
  if (trade.status === 'partial') return { ok: true, kind: 'partial', label: 'Ejecutada parcialmente' }

  // status === 'failed' — order_id prefix tells us WHY (set in router.py)
  if (trade.order_id.startsWith('unfilled')) {
    return {
      ok: false, kind: 'unfilled',
      label: 'No se llenó a tiempo',
      detail: 'Nadie tomó tu precio antes de que cerrara la ventana. No se arriesgó ni se descontó nada de tu saldo.',
    }
  }
  if (trade.order_id.startsWith('rejected')) {
    return {
      ok: false, kind: 'rejected',
      label: 'Rechazada por Polymarket',
      detail: 'El exchange rechazó la orden (precio inválido, mercado cerrado, o saldo insuficiente). No se descontó nada.',
    }
  }
  return {
    ok: false, kind: 'error',
    label: 'Error al enviar la orden',
    detail: 'Hubo un problema de conexión o de datos al intentar operar. No se descontó nada de tu saldo.',
  }
}

export function TradeAlert() {
  const trades = useMirofishStore(s => s.trades)
  const signal = useMirofishStore(s => s.signal)
  const stats = useMirofishStore(s => s.stats)
  const [visible, setVisible] = useState(false)
  const [entered, setEntered] = useState(false)
  const lastTradeId = useRef<string | null>(null)

  useEffect(() => {
    if (!trades.length) return
    const latest = trades[0]
    if (latest.order_id === lastTradeId.current) return
    lastTradeId.current = latest.order_id

    setVisible(true)
    setEntered(false)
    const t0 = requestAnimationFrame(() => setEntered(true))
    const t2 = setTimeout(() => setVisible(false), 9000)
    return () => { cancelAnimationFrame(t0); clearTimeout(t2) }
  }, [trades])

  const trade = trades[0]
  if (!visible || !trade) return null

  const outcome = classify(trade)
  const bankroll = parseFloat(stats?.current_bankroll ?? '0')
  const edge = signal?.edge ?? 0
  const kelly = signal?.kelly_fraction ?? 0
  const amount = parseFloat(trade.filled_amount || signal?.usdc_amount || '0')
  const dirWord = trade.side === 'YES' ? 'SUBE' : 'BAJA'
  const accent = outcome.ok ? (trade.side === 'YES' ? 'var(--green)' : 'var(--red)') : 'var(--yellow)'
  const accentRgb = outcome.ok ? (trade.side === 'YES' ? '195,232,141' : '240,113,120') : '255,203,107'

  return (
    <div
      className="fixed bottom-8 right-4 z-50 w-80 rounded-2xl shadow-2xl overflow-hidden transition-all duration-300 ease-out"
      style={{
        border: `1px solid ${accent}`,
        background: 'rgba(27,30,43,0.98)',
        boxShadow: `0 8px 32px rgba(${accentRgb},0.25)`,
        opacity: entered ? 1 : 0,
        transform: entered ? 'translateY(0) scale(1)' : 'translateY(12px) scale(0.97)',
      }}
    >
      {/* Header */}
      <div
        className="flex items-center justify-between px-4 py-3"
        style={{ background: `rgba(${accentRgb},0.12)` }}
      >
        <div className="flex items-center gap-2.5">
          <span
            className="flex items-center justify-center w-6 h-6 rounded-full text-[13px] flex-shrink-0"
            style={{ background: `rgba(${accentRgb},0.2)`, color: accent }}
          >
            {outcome.ok ? '✓' : '!'}
          </span>
          <div className="leading-tight">
            <div className="text-[11px] font-bold" style={{ color: accent }}>{outcome.label}</div>
            {outcome.ok && (
              <div className="text-[9px] text-[var(--text-muted)]">
                apostando a que BTC <span style={{ color: accent, fontWeight: 700 }}>{dirWord}</span>
              </div>
            )}
          </div>
        </div>
        <button
          onClick={() => setVisible(false)}
          className="text-[var(--text-muted)] text-xs hover:text-[var(--text)] w-5 h-5 flex items-center justify-center rounded hover:bg-white/5"
        >
          ✕
        </button>
      </div>

      {/* Body */}
      <div className="px-4 py-3 space-y-2.5 text-[10px]">
        {outcome.ok ? (
          <>
            <div className="flex items-baseline gap-2">
              <span className="text-[var(--text-muted)]">MONTO APOSTADO</span>
              <span className="text-2xl font-bold" style={{ color: accent }}>${amount.toFixed(2)}</span>
              <span className="text-[var(--text-muted)]">USD</span>
            </div>

            <div className="border-t border-[var(--border)] pt-2.5 grid grid-cols-2 gap-x-4 gap-y-1.5">
              <Row label="VENTAJA" value={`${(edge * 100).toFixed(1)}%`} color={edge > 0.05 ? 'var(--green)' : 'var(--yellow)'} />
              <Row label="% DEL SALDO" value={`${(kelly * 100).toFixed(1)}%`} color="var(--cyan)" />
              <Row label="SALDO" value={`$${bankroll.toFixed(2)}`} />
              <Row label="PRECIO" value={`${parseFloat(trade.avg_price).toFixed(3)}`} />
            </div>

            {outcome.kind === 'paper' && (
              <div className="text-[8px] text-[var(--yellow)] bg-[rgba(255,203,107,0.08)] rounded px-2 py-1">
                Simulado — no es dinero real
              </div>
            )}
          </>
        ) : (
          <>
            <div className="text-[var(--text)] leading-relaxed">{outcome.detail}</div>
            <div className="flex items-center gap-2 text-[9px] text-[var(--text-muted)] pt-1 border-t border-[var(--border)]">
              <span>intento: <span className="text-[var(--text)] font-bold">${amount.toFixed(2)}</span></span>
              <span>·</span>
              <span>dirección: <span style={{ color: trade.side === 'YES' ? 'var(--green)' : 'var(--red)' }} className="font-bold">{dirWord}</span></span>
            </div>
          </>
        )}

        <div className="text-[8px] text-[var(--text-muted)] truncate pt-1">
          Mercado: {trade.market_id.slice(0, 32)}…
        </div>
      </div>

      {/* Auto-dismiss bar */}
      <div className="h-0.5 mx-4 mb-3 bg-[var(--border)] rounded overflow-hidden">
        <div
          className="h-full rounded"
          style={{ background: accent, animation: 'shrink 9s linear forwards' }}
        />
      </div>

      <style>{`
        @keyframes shrink { from { width: 100% } to { width: 0% } }
      `}</style>
    </div>
  )
}

function Row({ label, value, color }: { label: string; value: string; color?: string }) {
  return (
    <div>
      <div className="text-[7px] text-[var(--text-muted)] tracking-wider">{label}</div>
      <div className="font-bold" style={{ color: color || 'var(--text)' }}>{value}</div>
    </div>
  )
}
