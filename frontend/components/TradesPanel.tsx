'use client'
import { useMirofishStore } from '@/lib/store'
import { InfoTooltip } from './InfoTooltip'

// Bet history in plain sentences — newest first, one line each.
export function TradesPanel() {
  const { tradeResolutions, trades, market } = useMirofishStore()

  const open = trades[0]
  const betInPlay = !!(open && market && open.market_id === market.market_id
    && ['paper', 'filled'].includes(open.status))

  return (
    <div className="panel">
      <div className="panel-header">
        <span className="flex items-center gap-1.5">
          🧾 HISTORIAL DE APUESTAS
          <InfoTooltip text="Cada línea es una apuesta terminada: a qué apostó el sistema, cuánto puso y cómo salió. La más reciente arriba." />
        </span>
        <span className="normal-case text-[var(--text-dim)]">{tradeResolutions.length} resueltas</span>
      </div>

      <div className="flex-1 overflow-y-auto px-2 py-1.5 min-h-0">
        {betInPlay && open && (
          <div className="flex items-center gap-2 px-2 py-1.5 mb-1 rounded border border-[var(--yellow)] bg-[rgba(255,203,107,0.06)] text-[9.5px] animate-slide-in">
            <span className="w-1.5 h-1.5 rounded-full bg-[var(--yellow)] animate-pulse-dot flex-shrink-0" />
            <span className="text-[var(--text-muted)]">{hhmm(open.timestamp)}</span>
            <span className="text-[var(--text)]">
              <b className="text-[var(--yellow)]">EN JUEGO</b> · ${parseFloat(open.filled_amount).toFixed(2)} a que{' '}
              <b style={{ color: open.side === 'YES' ? 'var(--green)' : 'var(--red)' }}>
                {open.side === 'YES' ? 'SUBE ▲' : 'BAJA ▼'}
              </b>
            </span>
            <span className="ml-auto text-[8px] text-[var(--text-muted)]">esperando resultado…</span>
          </div>
        )}

        {!tradeResolutions.length && !betInPlay && (
          <div className="text-center text-[9px] text-[var(--text-muted)] py-6 leading-relaxed">
            Aún no hay apuestas terminadas.<br />
            Cuando el sistema vea una oportunidad clara, apostará y aparecerá aquí.
          </div>
        )}

        {tradeResolutions.map((r, i) => (
          <div
            key={`${r.ts}-${i}`}
            className="flex items-center gap-2 px-2 py-1.5 rounded text-[9.5px] border-b border-[rgba(59,63,88,0.4)] last:border-0"
          >
            <span className="text-[var(--text-muted)] flex-shrink-0">{hhmm(r.ts)}</span>
            <span className="text-[var(--text)]">
              ${r.amount.toFixed(2)} a que{' '}
              <b style={{ color: r.side === 'YES' ? 'var(--green)' : 'var(--red)' }}>
                {r.side === 'YES' ? 'SUBE ▲' : 'BAJA ▼'}
              </b>
            </span>
            <span className="text-[8px] text-[var(--text-dim)] hidden xl:inline">
              BTC {fmtK(r.btc_start)} → {fmtK(r.btc_end)}
            </span>
            <span className="ml-auto font-bold flex-shrink-0" style={{ color: r.won ? 'var(--green)' : 'var(--red)' }}>
              {r.won ? '✓ GANÓ' : '✗ PERDIÓ'} {r.pnl >= 0 ? '+' : '−'}${Math.abs(r.pnl).toFixed(2)}
            </span>
          </div>
        ))}
      </div>
    </div>
  )
}

function hhmm(iso: string): string {
  const d = new Date(iso)
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

function fmtK(v: number): string {
  return '$' + v.toLocaleString('en-US', { maximumFractionDigits: 0 })
}
