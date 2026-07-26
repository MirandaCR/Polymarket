'use client'
import { useEffect } from 'react'
import { useMirofishStore } from '@/lib/store'
import { InfoTooltip } from './InfoTooltip'

// Live narration strip: every meaningful event, one plain sentence each,
// newest on top — so the user always knows "what just happened".
export function ActivityFeed() {
  const { activity, connected, hydrateActivity } = useMirofishStore()

  // Restore persisted narration after hydration (reload-proof)
  useEffect(() => { hydrateActivity() }, [hydrateActivity])

  return (
    <div className="panel">
      <div className="panel-header">
        <span className="flex items-center gap-1.5">
          📡 ACTIVIDAD EN VIVO
          <InfoTooltip text="Narración en tiempo real de todo lo que hace el sistema: rondas que abren, apuestas que entran, resultados, pausas y re-entrenamientos del cerebro." />
        </span>
        <span className={`flex items-center gap-1 normal-case ${connected ? 'text-[var(--green)]' : 'text-[var(--red)]'}`}>
          <span className={`w-1.5 h-1.5 rounded-full ${connected ? 'bg-[var(--green)] animate-pulse-dot' : 'bg-[var(--red)]'}`} />
          {connected ? 'en directo' : 'sin conexión'}
        </span>
      </div>

      <div className="flex-1 overflow-y-auto px-2 py-1 min-h-0">
        {!activity.length && (
          <div className="text-[9px] text-[var(--text-muted)] py-2 px-1">
            Esperando eventos… aquí se narra cada cosa que pasa (rondas, apuestas, resultados).
          </div>
        )}
        {activity.map((a, i) => (
          <div
            key={`${a.ts}-${i}`}
            className={`flex items-center gap-2 py-[3px] text-[9.5px] ${i === 0 ? 'animate-slide-in' : ''}`}
            style={{ opacity: Math.max(0.45, 1 - i * 0.04) }}
          >
            <span className="text-[var(--text-muted)] flex-shrink-0 tabular-nums">
              {new Date(a.ts).toLocaleTimeString('es', { hour: '2-digit', minute: '2-digit', second: '2-digit' })}
            </span>
            <span className="flex-shrink-0">{a.icon}</span>
            <span className="truncate" style={{ color: a.color || 'var(--text)' }}>{a.text}</span>
          </div>
        ))}
      </div>
    </div>
  )
}
