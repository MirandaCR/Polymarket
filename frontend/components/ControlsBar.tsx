'use client'
import { useEffect, useState } from 'react'
import { useMirofishStore } from '@/lib/store'
import { InfoTooltip } from './InfoTooltip'

const API = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8888'

// User controls: pause/resume betting, reset session, adjust risk limits.
export function ControlsBar() {
  const { tradingPaused, setTradingPaused, tradingMode, stats } = useMirofishStore()
  const [maxPct, setMaxPct] = useState<string>('')
  const [maxUsd, setMaxUsd] = useState<string>('')
  const [autopilot, setAutopilot] = useState<boolean | null>(null)
  const [busy, setBusy] = useState(false)

  // Seed current values from the backend
  useEffect(() => {
    fetch(`${API}/control/status`)
      .then((r) => r.json())
      .then((d) => {
        setTradingPaused(!!d.trading_paused)
        setMaxPct(String(Math.round((d.max_position_pct ?? 0.1) * 100)))
        setMaxUsd(String(Math.round(d.max_trade_usdc_live ?? 5)))
        setAutopilot(!!d.autopilot?.enabled)
      })
      .catch(() => { /* backend offline */ })
  }, [setTradingPaused])

  const post = async (path: string, body?: object) => {
    setBusy(true)
    try {
      const r = await fetch(`${API}${path}`, {
        method: 'POST',
        headers: body ? { 'Content-Type': 'application/json' } : undefined,
        body: body ? JSON.stringify(body) : undefined,
      })
      return await r.json()
    } catch { return null } finally { setBusy(false) }
  }

  const togglePause = async () => {
    const d = await post(tradingPaused ? '/control/resume' : '/control/pause')
    if (d?.ok) setTradingPaused(!!d.trading_paused)
  }

  const reset = async () => {
    const ok = window.confirm(
      tradingMode === 'live'
        ? '¿Reiniciar la sesión? Las estadísticas vuelven a cero (tu dinero real no se toca).'
        : '¿Reiniciar la sesión de práctica? El dinero virtual vuelve a $100 y las estadísticas a cero.'
    )
    if (ok) await post('/control/reset')
  }

  const applyLimit = async () => {
    const v = parseFloat(maxPct)
    if (!isFinite(v) || v < 1 || v > 50) return
    await post('/control/limits', { max_position_pct: v / 100 })
  }

  const applyMaxUsd = async () => {
    const v = parseFloat(maxUsd)
    if (!isFinite(v) || v < 1 || v > 1000) return
    await post('/control/limits', { max_trade_usdc_live: v })
  }

  const toggleAutopilot = async () => {
    if (autopilot === null) return
    const next = !autopilot
    if (next) {
      const ok = window.confirm(
        '🤖 ¿Activar el PILOTO AUTOMÁTICO?\n\n' +
        'El sistema pasará SOLO a DINERO REAL cuando sostenga ≥57% de aciertos en 150 apuestas verificadas ' +
        '(y volverá solo a práctica si el rendimiento cae). Cada cambio se narra en ACTIVIDAD.\n\n¿Continuar?'
      )
      if (!ok) return
    }
    const d = await post('/control/limits', { autopilot_enabled: next })
    if (d?.ok) setAutopilot(next)
  }

  // Visible risk: how big can the NEXT bet be? (audit finding #3 — the user
  // shouldn't have to wait for a bet to learn its possible size)
  const bankroll = stats ? parseFloat(stats.current_bankroll) : 0
  const pctCap = (parseFloat(maxPct) || 10) / 100
  const nextMax = tradingMode === 'live'
    ? Math.min(bankroll * pctCap, parseFloat(maxUsd) || 5)
    : bankroll * 0.25 // paper: pure Kelly, capped at 25% by the formula itself

  return (
    // flex-wrap + nowrap units: at high zoom the row overflows — controls must
    // wrap as WHOLE pieces onto a second line, never break text mid-word
    // ("PAUSAR / APUESTAS" split across lines read as broken UI)
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5 px-3 py-2 bg-[var(--bg-card)]">
      <button
        onClick={togglePause}
        disabled={busy}
        className="flex items-center justify-center gap-1.5 px-3 py-1.5 rounded border text-[10px] font-bold tracking-wider transition-all hover:opacity-80 active:scale-95 whitespace-nowrap"
        style={tradingPaused
          ? { borderColor: 'var(--green)', color: 'var(--green)', background: 'rgba(195,232,141,0.08)' }
          : { borderColor: 'var(--orange)', color: 'var(--orange)', background: 'rgba(247,140,108,0.08)' }}
        title={tradingPaused
          ? 'Reanudar: el sistema vuelve a poder apostar'
          : 'Pausar: no se abren apuestas nuevas. El análisis y el aprendizaje siguen corriendo.'}
      >
        {tradingPaused ? '▶ REANUDAR' : '⏸ PAUSAR'}
      </button>

      <button
        onClick={toggleAutopilot}
        disabled={busy || autopilot === null}
        className="flex items-center justify-center gap-1 px-2.5 py-1.5 rounded border text-[10px] font-bold transition-all active:scale-95 whitespace-nowrap"
        style={autopilot
          ? { borderColor: 'var(--cyan)', color: 'var(--cyan)', background: 'rgba(137,221,255,0.08)' }
          : { borderColor: 'var(--border-bright)', color: 'var(--text-muted)' }}
        title={autopilot
          ? 'Piloto automático ACTIVO: pasa solo a dinero real con ≥57% en 150 apuestas verificadas, y vuelve solo a práctica si los aciertos recientes caen bajo 50%. Click para desactivar.'
          : 'Piloto automático APAGADO: los cambios de modo son solo manuales. Click para activar.'}
      >
        🤖 {autopilot ? 'AUTO ON' : 'AUTO OFF'}
      </button>

      <button
        onClick={reset}
        disabled={busy}
        className="flex items-center justify-center gap-1 px-3 py-1.5 rounded border border-[var(--border-bright)] text-[10px] font-bold text-[var(--text-muted)] hover:text-[var(--text)] hover:border-[var(--text-muted)] transition-all active:scale-95 whitespace-nowrap"
        title="Empezar de cero: dinero de práctica a $100 y estadísticas en blanco"
      >
        ♻ RESET
      </button>

      <span
        className="text-[9px] text-[var(--text-muted)] whitespace-nowrap ml-auto"
        title={tradingMode === 'live'
          ? 'Máximo que puede poner la próxima apuesta con dinero real (el menor entre el % y el tope $).'
          : 'Máximo teórico de la próxima apuesta de práctica (Kelly nunca pasa del 25% del saldo).'}
      >
        próx. apuesta ≤ <b className="text-[var(--cyan)] text-[10px]">${nextMax.toFixed(2)}</b>
      </span>

      {/* Bet-size cap only exists in LIVE mode — practice runs uncapped Kelly
          so the simulated results reflect the strategy's true behavior */}
      {tradingMode === 'live' && (
        <div className="flex items-center gap-1 whitespace-nowrap">
          <span className="text-[8px] text-[var(--text-muted)] tracking-wider leading-tight">
            APUESTA<br />MÁX
          </span>
          <input
            value={maxPct}
            onChange={(e) => setMaxPct(e.target.value.replace(/[^0-9]/g, ''))}
            onKeyDown={(e) => e.key === 'Enter' && applyLimit()}
            onBlur={applyLimit}
            className="w-10 bg-[var(--bg-card2)] border border-[var(--border)] rounded px-1 py-1 text-center text-[11px] font-bold text-[var(--cyan)] outline-none focus:border-[var(--cyan)]"
            inputMode="numeric"
          />
          <span className="text-[10px] text-[var(--text-muted)]">%</span>
          <InfoTooltip text="Solo en dinero real: porcentaje máximo de tu saldo en UNA sola apuesta. Ejemplo: con $100 y 10%, ninguna apuesta supera $10. Se aplica al instante (Enter o clic fuera)." />

          <span className="text-[8px] text-[var(--text-muted)] tracking-wider leading-tight ml-2">
            TOPE<br />$
          </span>
          <input
            value={maxUsd}
            onChange={(e) => setMaxUsd(e.target.value.replace(/[^0-9]/g, ''))}
            onKeyDown={(e) => e.key === 'Enter' && applyMaxUsd()}
            onBlur={applyMaxUsd}
            className="w-10 bg-[var(--bg-card2)] border border-[var(--border)] rounded px-1 py-1 text-center text-[11px] font-bold text-[var(--orange)] outline-none focus:border-[var(--orange)]"
            inputMode="numeric"
          />
          <InfoTooltip text="Techo ABSOLUTO en dólares por apuesta con dinero real, sin importar porcentajes. Doble candado de seguridad: se verifica de nuevo en el instante exacto de enviar la orden, contra tu saldo real de ese momento." />
        </div>
      )}
    </div>
  )
}
