'use client'
import { useWebSocket } from '@/lib/useWS'
import { Header } from '@/components/Header'
import { TVChart } from '@/components/TVChart'
import { NowPanel } from '@/components/NowPanel'
import { StatsPanel } from '@/components/StatsPanel'
import { TradesPanel } from '@/components/TradesPanel'
import { TradeAlert } from '@/components/TradeAlert'
import { ControlsBar } from '@/components/ControlsBar'
import { ActivityFeed } from '@/components/ActivityFeed'

// Single-view dashboard:
//   ┌ Header: marca · modo · saldo · conexiones · estado ─┐
//   ├ TVChart (protagonista) ──────────┬ CONTROLES        ┤
//   │  precio BTC en vivo, velas 5m,   ├ AHORA MISMO      ┤
//   │  precio a vencer, apuestas       ├ RESULTADOS       ┤
//   ├ ACTIVIDAD EN VIVO (narración) ───┤ HISTORIAL        ┤
//   └──────────────────────────────────┴──────────────────┘
export default function Dashboard() {
  useWebSocket()

  return (
    // Zoom-proof layout: the app has a REAL minimum size (1080×~910). When
    // the viewport (or browser zoom) shrinks below it, the whole page scrolls
    // instead of clipping panels or exposing raw background bands. At normal
    // zoom everything fits exactly and no scrollbar appears. Both columns
    // always share the same fixed height, so no mismatched-height gaps.
    <div className="h-screen overflow-auto">
      <div className="min-w-[1080px] flex flex-col" style={{ minHeight: '100%' }}>
        <Header />

        <main
          className="flex gap-[1px] bg-[var(--border)] p-[1px]"
          style={{ height: 'max(calc(100vh - 49px), 860px)' }}
        >
          {/* The chart is the star — everything else supports it */}
          <section className="flex-1 min-w-0 flex flex-col gap-[1px]">
            <div className="flex-1 min-h-0"><TVChart /></div>
            <div className="h-[118px] flex-shrink-0"><ActivityFeed /></div>
          </section>

          <aside className="w-[360px] flex-shrink-0 flex flex-col gap-[1px] min-h-0">
            <div className="flex-shrink-0"><ControlsBar /></div>
            <div className="flex-shrink-0"><NowPanel /></div>
            <div className="flex-shrink-0"><StatsPanel /></div>
            <div className="flex-1 min-h-0"><TradesPanel /></div>
          </aside>
        </main>

        <TradeAlert />
      </div>
    </div>
  )
}
