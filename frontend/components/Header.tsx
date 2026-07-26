'use client'
import { useEffect, useState } from 'react'
import { useMirofishStore } from '@/lib/store'
import { InfoTooltip } from './InfoTooltip'

const API = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8888'

async function setMode(next: 'paper' | 'live', current: 'paper' | 'live') {
  if (next === current) return
  if (next === 'live') {
    const ok = window.confirm(
      '⚠ ¿Cambiar a DINERO REAL?\n\nEsto enviará órdenes reales a Polymarket usando tu wallet.\n\n¿Continuar?'
    )
    if (!ok) return
  }
  try { await fetch(`${API}/mode/${next}`, { method: 'POST' }) } catch { /* offline */ }
}

export function Header() {
  const { connected, status, tradingMode, btcTick, market, wallet, stats, tradingPaused } = useMirofishStore()

  // Feed freshness: BTC source is "live" if a tick arrived in the last 15s
  const [binanceLive, setBinanceLive] = useState(false)
  const lastTickTs = btcTick?.ts
  useEffect(() => {
    const check = () => setBinanceLive(!!lastTickTs && Date.now() - new Date(lastTickTs).getTime() < 15000)
    check()
    const id = setInterval(check, 5000)
    return () => clearInterval(id)
  }, [lastTickTs])
  const polyLive = !!market && !market.market_id.startsWith('mock_')

  const bankroll = stats ? parseFloat(stats.current_bankroll) : 0
  const walletReal = wallet ? parseFloat(wallet.total_usdc) : null

  const statusEs =
    tradingPaused ? 'EN PAUSA'
    : status === 'RUNNING' ? 'OPERANDO'
    : status === 'CIRCUIT_BREAKER' ? 'PAUSA DE SEGURIDAD'
    : status === 'RECONNECTING' ? 'RECONECTANDO' : status

  return (
    <header className="flex items-center gap-4 px-4 h-12 border-b border-[var(--border)] bg-[var(--bg-card)] flex-shrink-0">
      <div className="flex items-center gap-2">
        {/* Mini brand logo — same design as the browser-tab icon */}
        <svg viewBox="0 0 64 64" className="w-7 h-7 flex-shrink-0" aria-label="BitBin Quant Trader">
          <rect width="64" height="64" rx="14" fill="#12162a" stroke="var(--border-bright)" strokeWidth="2" />
          <rect x="18" y="20" width="2.5" height="30" rx="1.25" fill="#c3e88d" opacity="0.85" />
          <rect x="31" y="12" width="2.5" height="26" rx="1.25" fill="#f07178" opacity="0.85" />
          <rect x="44" y="16" width="2.5" height="32" rx="1.25" fill="#c3e88d" opacity="0.85" />
          <rect x="14" y="26" width="10.5" height="16" rx="2.5" fill="#c3e88d" />
          <rect x="27" y="17" width="10.5" height="13" rx="2.5" fill="#f07178" />
          <rect x="40" y="22" width="10.5" height="18" rx="2.5" fill="#c3e88d" />
          <path d="M9 52 L22 45 L34 49 L55 30" stroke="#89ddff" strokeWidth="4" fill="none" strokeLinecap="round" strokeLinejoin="round" />
          <circle cx="55" cy="30" r="4" fill="#89ddff" />
        </svg>
        <div className="leading-none">
          <div className="font-bold text-[14px] tracking-wider">
            <span className="text-[var(--cyan)]">BIT</span><span className="text-[var(--green)]">BIN</span>
            <span className="text-[var(--text-muted)] font-normal text-[10px] tracking-widest"> QUANT TRADER</span>
          </div>
          <div className="text-[9px] text-[var(--text-muted)] tracking-wider mt-0.5">BTC 5 MIN · POLYMARKET</div>
        </div>
      </div>

      {/* Mode selector — both options always visible, active one highlighted */}
      <div className="flex items-center rounded border border-[var(--border-bright)] overflow-hidden" title="Elige entre practicar sin riesgo o apostar con tu dinero real">
        <button
          onClick={() => setMode('paper', tradingMode)}
          className="flex items-center gap-1 px-2.5 py-1 text-[9px] font-bold tracking-wider transition-all"
          style={tradingMode === 'paper'
            ? { color: 'var(--bg)', background: 'var(--cyan)' }
            : { color: 'var(--text-muted)', background: 'transparent' }}
        >
          {tradingMode === 'paper' && <span className="w-1.5 h-1.5 rounded-full bg-[var(--bg)]" />}
          PRÁCTICA
        </button>
        <button
          onClick={() => setMode('live', tradingMode)}
          className="flex items-center gap-1 px-2.5 py-1 text-[9px] font-bold tracking-wider transition-all"
          style={tradingMode === 'live'
            ? { color: '#fff', background: 'var(--red)' }
            : { color: 'var(--text-muted)', background: 'transparent' }}
        >
          {tradingMode === 'live' && <span className="w-1.5 h-1.5 rounded-full bg-white animate-pulse" />}
          DINERO REAL
        </button>
      </div>

      {/* Money at a glance */}
      <div className="flex items-baseline gap-1.5">
        <span className="text-[8px] text-[var(--text-muted)] tracking-wider">SALDO</span>
        <span className="text-[15px] font-bold text-[var(--cyan)]">${bankroll.toFixed(2)}</span>
        {tradingMode === 'live' && walletReal !== null && (
          <span className="text-[8px] text-[var(--text-muted)]" title="Saldo verificado on-chain">✓ wallet</span>
        )}
        <InfoTooltip text={tradingMode === 'live'
          ? 'Tu dinero real disponible en Polymarket (USDC), verificado contra la blockchain cada 30 segundos.'
          : 'Dinero de práctica: el sistema simula apuestas con reglas idénticas a las reales (incluye comisiones) pero sin arriesgar nada.'} />
      </div>

      <div className="flex-1" />

      {/* Connections — symbol + color (color alone is invisible to
          colorblind users) and ≥9px labels */}
      <div className="flex items-center gap-3 text-[9px] text-[var(--text-muted)]">
        <Dot on={connected} label="SISTEMA" tip="Conexión con el motor de trading que corre en tu máquina." />
        <Dot on={binanceLive} label="PRECIO BTC" tip="Precio de Bitcoin en vivo desde Binance (el número grande del gráfico)." />
        <Dot on={polyLive} label="POLYMARKET" tip="Mercado de apuestas real de Polymarket donde se opera." />
      </div>

      {/* System status */}
      <span
        className="text-[9px] font-bold px-2 py-0.5 rounded border"
        style={status === 'CIRCUIT_BREAKER' || tradingPaused
          ? { color: 'var(--orange)', borderColor: 'var(--orange)' }
          : connected
            ? { color: 'var(--green)', borderColor: 'var(--green)' }
            : { color: 'var(--red)', borderColor: 'var(--red)' }}
      >
        {connected ? statusEs : 'DESCONECTADO'}
      </span>
    </header>
  )
}

function Dot({ on, label, tip }: { on: boolean; label: string; tip: string }) {
  return (
    <span className="flex items-center gap-1" title={tip}>
      <span
        className="font-bold"
        style={{ color: on ? 'var(--green)' : 'var(--red)' }}
        aria-label={on ? 'conectado' : 'desconectado'}
      >
        {on ? '✓' : '✕'}
      </span>
      {label}
    </span>
  )
}
