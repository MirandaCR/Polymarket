'use client'
import { useEffect, useState } from 'react'
import { useMirofishStore } from '@/lib/store'
import { InfoTooltip } from './InfoTooltip'

const API = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8888'

interface AggWindow { n: number; wins: number; win_rate: number | null; pnl: number }
interface AggStats { last_24h: AggWindow; verified: AggWindow; verified_since: string }

// Session results + persistent scoped metrics + the "brain" status.
export function StatsPanel() {
  const { stats, tradingMode, trainingStatus, setTrainingStatus, wallet } = useMirofishStore()
  const [agg, setAgg] = useState<AggStats | null>(null)

  // Poll training/model status + persistent aggregates (not in the WS stream)
  useEffect(() => {
    let alive = true
    const load = async () => {
      try {
        const r = await fetch(`${API}/training-status`)
        if (alive && r.ok) setTrainingStatus(await r.json())
        const a = await fetch(`${API}/stats/aggregate`)
        if (alive && a.ok) setAgg(await a.json())
      } catch { /* backend offline */ }
    }
    load()
    const id = setInterval(load, 30000)
    return () => { alive = false; clearInterval(id) }
  }, [setTrainingStatus])

  const bankroll = stats ? parseFloat(stats.current_bankroll) : 0
  const pnl = stats ? parseFloat(stats.total_pnl) : 0
  const wins = stats?.winning_trades ?? 0
  const totalBets = stats?.total_trades ?? 0
  const losses = Math.max(0, totalBets - wins)
  const winPct = totalBets > 0 ? Math.round((wins / totalBets) * 100) : null
  const walletReal = wallet ? parseFloat(wallet.total_usdc) : null

  const modelTrained = trainingStatus?.model_trained
  const retrain = trainingStatus?.auto_retrain
  const newRows = retrain ? Math.max(0, (trainingStatus?.labeled_rows ?? 0) - retrain.rows_at_last_attempt) : 0
  const retrainPct = retrain && retrain.min_new_rows > 0
    ? Math.min(100, Math.round((newRows / retrain.min_new_rows) * 100)) : 0

  return (
    <div className="panel">
      <div className="panel-header">
        <span className="flex items-center gap-1.5">
          📊 RESULTADOS DE LA SESIÓN
          <InfoTooltip text="Cómo va el sistema desde que se encendió. En modo SIMULADO el dinero es de práctica; en DINERO REAL es tu saldo de verdad en Polymarket." />
        </span>
        <span className="normal-case" style={{ color: tradingMode === 'live' ? 'var(--red)' : 'var(--text-dim)' }}>
          {tradingMode === 'live' ? 'dinero real' : 'dinero de práctica'}
        </span>
      </div>

      <div className="grid grid-cols-2 gap-2 p-3">
        <Tile
          label={tradingMode === 'live' ? 'MI DINERO' : 'DINERO DE PRÁCTICA'}
          value={`$${bankroll.toFixed(2)}`}
          color="var(--cyan)"
          tooltip={tradingMode === 'live'
            ? 'Tu saldo real en Polymarket ahora mismo (se verifica contra la blockchain cada 30s).'
            : 'Saldo virtual para probar el sistema sin arriesgar nada. Empieza en $100.'}
        />
        <Tile
          label="RESULTADO HOY"
          value={`${pnl >= 0 ? '+' : '−'}$${Math.abs(pnl).toFixed(2)}`}
          color={pnl >= 0 ? 'var(--green)' : 'var(--red)'}
          tooltip="Cuánto se ha ganado o perdido en esta sesión: saldo actual menos saldo inicial. Es el número real, no un estimado."
        />
        <Tile
          label="ACIERTOS"
          value={winPct !== null ? `${winPct}%` : '—'}
          sub={totalBets > 0 ? `${wins} bien · ${losses} mal` : 'aún sin apuestas'}
          color={winPct === null ? 'var(--text-muted)' : winPct >= 55 ? 'var(--green)' : 'var(--orange)'}
          tooltip="De todas las apuestas resueltas, cuántas adivinaron la dirección. Para ganar dinero de forma sostenida se necesita más del ~55%."
        />
        <Tile
          label="RONDAS SIN APOSTAR"
          value={String(stats?.skipped ?? 0)}
          color="var(--text)"
          tooltip="Veces que el sistema analizó y decidió NO apostar por falta de ventaja clara. Es señal de disciplina, no de fallo."
        />
      </div>

      {/* Scoped persistent metrics — session tiles above reset on every
          restart; these survive (computed from the persisted history) */}
      {agg && (
        <div className="mx-3 mb-2 rounded border border-[var(--border)] bg-[var(--bg-card2)] px-2.5 py-1.5">
          <div className="flex items-center justify-between text-[9px]">
            <span className="text-[var(--text-muted)] flex items-center gap-1">
              ÚLTIMAS 24H
              <InfoTooltip text="Rendimiento de las últimas 24 horas, contando TODAS las apuestas (sobrevive a reinicios, a diferencia de los números de sesión de arriba)." />
            </span>
            <ScopeStat w={agg.last_24h} />
          </div>
          <div className="flex items-center justify-between text-[9px] mt-1 pt-1 border-t border-[var(--border)]">
            <span className="text-[var(--text-muted)] flex items-center gap-1">
              MEDICIÓN CONFIABLE
              <InfoTooltip text="Solo apuestas medidas con el sistema blindado de triple verificación (Polymarket + Chainlink + Binance). Las anteriores tenían un error de medición y no cuentan. Este es EL número para decidir si pasar a dinero real: se necesita ≥57% sostenido." />
            </span>
            <ScopeStat w={agg.verified} />
          </div>
        </div>
      )}

      {/* The brain */}
      <div className="mx-3 mb-3 rounded border border-[var(--border)] bg-[var(--bg-card2)] px-2.5 py-2">
        <div className="flex items-center justify-between">
          <span className="text-[9px] font-bold text-[var(--text)] flex items-center gap-1.5">
            🧠 CEREBRO
            <InfoTooltip text="El modelo matemático que decide. Fue entrenado con 6 meses de historia de Bitcoin (207 mil ejemplos) y sigue aprendiendo solo con cada ronda real: se re-entrena automáticamente y solo se actualiza si la versión nueva demuestra ser mejor." />
          </span>
          <span className="text-[8px] font-bold" style={{ color: modelTrained ? 'var(--green)' : 'var(--orange)' }}>
            {modelTrained ? '● ENTRENADO' : '○ APRENDIENDO REGLAS BÁSICAS'}
          </span>
        </div>
        <div className="mt-1.5">
          <div className="flex justify-between text-[8px] text-[var(--text-muted)] mb-0.5">
            <span>aprendiendo de rondas reales</span>
            <span>{newRows}/{retrain?.min_new_rows ?? 250} para el próximo re-entrenamiento</span>
          </div>
          <div className="h-1.5 rounded-full bg-[var(--border)] overflow-hidden">
            <div
              className="h-full rounded-full transition-all duration-700"
              style={{ width: `${retrainPct}%`, background: 'linear-gradient(90deg, var(--cyan), var(--green))' }}
            />
          </div>
        </div>
        {/* Last retrain outcome — transparency about the brain's evolution */}
        {retrain?.last_attempt_ts && (
          <div className="text-[8.5px] text-[var(--text-muted)] mt-1.5">
            último intento {timeAgo(retrain.last_attempt_ts)}:{' '}
            {retrain.last_result === 'saved'
              ? <b className="text-[var(--green)]">modelo mejorado y desplegado ✓</b>
              : <b className="text-[var(--text)]">retador rechazado — se mantiene el campeón</b>}
          </div>
        )}
        {tradingMode === 'live' && walletReal !== null && (
          <div className="text-[8.5px] text-[var(--text-muted)] mt-1.5">
            wallet verificada: ${walletReal.toFixed(2)} USDC en Polygon
          </div>
        )}
      </div>
    </div>
  )
}

function ScopeStat({ w }: { w: AggWindow }) {
  if (!w.n) return <span className="text-[var(--text-dim)]">sin apuestas aún</span>
  const wr = Math.round((w.win_rate ?? 0) * 100)
  return (
    <span className="flex items-center gap-2">
      <b style={{ color: wr >= 55 ? 'var(--green)' : 'var(--orange)' }}>{wr}%</b>
      <span className="text-[var(--text-dim)]">{w.wins}/{w.n}</span>
      <b style={{ color: w.pnl >= 0 ? 'var(--green)' : 'var(--red)' }}>
        {w.pnl >= 0 ? '+' : '−'}${Math.abs(w.pnl).toFixed(0)}
      </b>
    </span>
  )
}

function timeAgo(iso: string): string {
  const mins = Math.max(1, Math.round((Date.now() - new Date(iso).getTime()) / 60000))
  if (mins < 60) return `hace ${mins} min`
  const h = Math.round(mins / 60)
  return h < 24 ? `hace ${h}h` : `hace ${Math.round(h / 24)}d`
}

function Tile({ label, value, sub, color, tooltip }: {
  label: string; value: string; sub?: string; color: string; tooltip: string
}) {
  return (
    <div className="rounded border border-[var(--border)] bg-[var(--bg-card2)] px-2.5 py-2">
      <div className="flex items-center gap-1 text-[8px] tracking-wider text-[var(--text-muted)]">
        {label}
        <InfoTooltip text={tooltip} />
      </div>
      <div className="text-[17px] font-bold leading-tight mt-0.5" style={{ color }}>{value}</div>
      {sub && <div className="text-[8px] text-[var(--text-dim)]">{sub}</div>}
    </div>
  )
}
