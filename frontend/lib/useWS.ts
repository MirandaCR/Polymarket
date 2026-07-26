'use client'
import { useEffect, useRef } from 'react'
import { useMirofishStore } from './store'

const WS_URL = process.env.NEXT_PUBLIC_WS_URL || 'ws://localhost:8888/ws'

export function useWebSocket() {
  const ws = useRef<WebSocket | null>(null)
  const {
    setConnected, setStatus, setStats, pushCandle, pushTrade,
    setSignal, pushReasoning, setMarket, setGraph, setWallet, pushBtcTick,
    setFeatures, pushEval, setPipeline,
    setTradingMode, pushBankrollSnapshot, pushResolution,
    setCandles, setHeartbeat, initState,
  } = useMirofishStore()

  useEffect(() => {
    let reconnectTimer: ReturnType<typeof setTimeout>

    function connect() {
      const socket = new WebSocket(WS_URL)
      ws.current = socket

      socket.onopen = () => {
        setConnected(true)
        setStatus('RUNNING')
      }

      socket.onclose = () => {
        setConnected(false)
        setStatus('RECONNECTING')
        reconnectTimer = setTimeout(connect, 3000)
      }

      socket.onerror = () => {
        setConnected(false)
      }

      socket.onmessage = (e) => {
        try {
          const { event, data } = JSON.parse(e.data)
          const st = useMirofishStore.getState()
          const now = new Date().toISOString()
          switch (event) {
            case 'init': initState(data); break
            case 'candle': pushCandle(data); break
            case 'trade': {
              pushTrade(data)
              // Narrate: bet placed / nobody took it / real failure
              const ok = ['paper', 'filled', 'partial'].includes(data.status)
              const side = data.side === 'YES' ? 'SUBE ▲' : 'BAJA ▼'
              if (ok) {
                st.pushActivity({ ts: now, icon: '🎯', text: `Apostó $${parseFloat(data.filled_amount).toFixed(2)} a que ${side}`, color: 'var(--yellow)' })
              } else if (data.status === 'unfilled') {
                st.pushActivity({ ts: now, icon: '🕳️', text: `Nadie tomó la orden (${side}) — sin posición esta vez`, color: 'var(--text-muted)' })
              } else {
                st.pushActivity({ ts: now, icon: '⚠️', text: `Orden rechazada (${data.status})`, color: 'var(--orange)' })
              }
              break
            }
            case 'signal': setSignal(data); break
            case 'reasoning': pushReasoning(data); break
            case 'market': {
              const prevId = st.market?.market_id
              if (data.market_id && data.market_id !== prevId) {
                st.pushActivity({ ts: now, icon: '🕐', text: 'Nueva ronda de 5 minutos abierta', color: 'var(--cyan)' })
              }
              setMarket(data)
              break
            }
            case 'graph': setGraph(data); break
            case 'wallet': setWallet(data); break
            case 'btc_tick': pushBtcTick(data); break
            case 'features': setFeatures(data); break
            case 'eval': pushEval(data); break
            case 'pipeline': setPipeline(data); break
            case 'heartbeat': setHeartbeat(data); break
            case 'candle_batch': setCandles(data); break  // historical bulk load
            case 'mode_change': {
              setTradingMode(data.trading_mode)
              st.pushActivity({
                ts: now, icon: data.trading_mode === 'live' ? '🔴' : '🔵',
                text: data.trading_mode === 'live' ? 'Cambió a DINERO REAL' : 'Cambió a modo práctica',
                color: data.trading_mode === 'live' ? 'var(--red)' : 'var(--cyan)',
              })
              break
            }
            case 'bankroll_snapshot': pushBankrollSnapshot(data); break
            case 'resolution': {
              pushResolution(data)
              st.pushActivity({
                ts: now, icon: data.won ? '✅' : '❌',
                text: `Ronda terminada: ${data.won ? 'GANÓ' : 'PERDIÓ'} ${data.pnl >= 0 ? '+' : '−'}$${Math.abs(data.pnl).toFixed(2)} (apostó a ${data.side === 'YES' ? 'SUBE' : 'BAJA'})`,
                color: data.won ? 'var(--green)' : 'var(--red)',
              })
              break
            }
            case 'control': {
              if ('trading_paused' in data) {
                st.setTradingPaused(!!data.trading_paused)
                st.pushActivity({
                  ts: now, icon: data.trading_paused ? '⏸️' : '▶️',
                  text: data.trading_paused ? 'Apuestas EN PAUSA (el análisis sigue)' : 'Apuestas reanudadas',
                  color: 'var(--orange)',
                })
              }
              break
            }
            case 'system_event': {
              st.pushActivity({ ts: now, icon: data.icon ?? 'ℹ️', text: data.text, color: data.color })
              break
            }
            case 'model_retrained': {
              st.pushActivity({
                ts: now, icon: '🧠',
                text: `El cerebro se re-entrenó con ${data.rows?.toLocaleString?.() ?? data.rows} ejemplos y mejoró`,
                color: 'var(--purple)',
              })
              break
            }
          }
        } catch { /* ignore */ }
      }
    }

    connect()
    return () => {
      clearTimeout(reconnectTimer)
      ws.current?.close()
    }
  }, [])
}
