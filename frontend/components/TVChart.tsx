'use client'
import { useEffect, useRef, useState } from 'react'
import {
  createChart, CandlestickSeries, AreaSeries, createSeriesMarkers,
  ColorType, CrosshairMode, LineStyle, LastPriceAnimationMode,
  type IChartApi, type ISeriesApi, type UTCTimestamp,
  type SeriesMarker, type Time, type IPriceLine,
} from 'lightweight-charts'
import { useMirofishStore } from '@/lib/store'
import { InfoTooltip } from './InfoTooltip'

// Palenight — same vars as globals.css (lightweight-charts needs raw values)
const C = {
  green: '#c3e88d', red: '#f07178', cyan: '#89ddff', yellow: '#ffcb6b',
  text: '#a6accd', muted: '#676e95', border: '#3b3f58',
}

// Candle timeframes + the per-tick pulse line. 5MIN is the betting frame
// (markers, store-fed); 1MIN/15MIN give fine context and the bigger picture,
// fetched straight from Binance's public REST and grown live from ticks.
type Tab = 'c1' | 'c5' | 'c15' | 'live'
const TF: Record<Exclude<Tab, 'live' | 'c5'>, { sec: number; interval: string; limit: number }> = {
  c1: { sec: 60, interval: '1m', limit: 240 },
  c15: { sec: 900, interval: '15m', limit: 192 },
}
const TF_SEC: Record<Exclude<Tab, 'live'>, number> = { c1: 60, c5: 300, c15: 900 }
const BINANCE_REST = 'https://data-api.binance.vision/api/v3/klines'

// lightweight-charts always RENDERS unix timestamps as UTC — the user saw the
// axis jump "17:00 → 18:00 → 11 → 01:00" (UTC midnight rollover) while their
// clock read evening. Standard fix: shift every chart-facing timestamp by the
// local offset so the axis shows THE USER'S clock (matching Polymarket's
// round times as they experience them).
const TZ_SHIFT = -new Date().getTimezoneOffset() * 60

function toSlotTime(iso: string): UTCTimestamp {
  return (Math.floor(new Date(iso).getTime() / 1000 / 300) * 300 + TZ_SHIFT) as UTCTimestamp
}

export function TVChart() {
  const containerRef = useRef<HTMLDivElement>(null)
  const chartRef = useRef<IChartApi | null>(null)
  const candleRef = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const areaRef = useRef<ISeriesApi<'Area'> | null>(null)
  const markersRef = useRef<ReturnType<typeof createSeriesMarkers<Time>> | null>(null)
  const priceLineRef = useRef<IPriceLine | null>(null)
  const areaPriceLineRef = useRef<IPriceLine | null>(null)
  const liveCandle = useRef<{ time: UTCTimestamp; open: number; high: number; low: number; close: number } | null>(null)
  const seededRef = useRef(false)
  const [tab, setTab] = useState<Tab>('c5')

  const { candles, btcTick, btcTickHistory, market, tradeResolutions, trades } = useMirofishStore()

  // ── Chart creation (once) ────────────────────────────────────────────────
  useEffect(() => {
    if (!containerRef.current) return
    const chart = createChart(containerRef.current, {
      layout: {
        // Distinct deep indigo — visually separates the chart pane from the
        // flat panels around it (user request: "que se distinga mejor")
        background: { type: ColorType.Solid, color: '#12162a' },
        textColor: C.muted,
        fontFamily: "'JetBrains Mono', 'Consolas', monospace",
        fontSize: 10,
        attributionLogo: false,
      },
      grid: {
        vertLines: { color: 'rgba(90,100,160,0.14)' },
        horzLines: { color: 'rgba(90,100,160,0.14)' },
      },
      rightPriceScale: { borderColor: C.border },
      timeScale: {
        borderColor: C.border,
        timeVisible: true,
        secondsVisible: false,
        rightOffset: 6,
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: C.muted, labelBackgroundColor: '#232738' },
        horzLine: { color: C.muted, labelBackgroundColor: '#232738' },
      },
      localization: {
        priceFormatter: (p: number) => '$' + p.toLocaleString('en-US', { maximumFractionDigits: 0 }),
      },
    })

    const candleSeries = chart.addSeries(CandlestickSeries, {
      upColor: C.green, downColor: C.red, borderVisible: false,
      wickUpColor: C.green, wickDownColor: C.red,
      priceLineColor: C.cyan, priceLineStyle: LineStyle.Dotted,
    })
    const areaSeries = chart.addSeries(AreaSeries, {
      lineColor: C.cyan, lineWidth: 2,
      topColor: 'rgba(137,221,255,0.22)', bottomColor: 'rgba(137,221,255,0)',
      lastPriceAnimation: LastPriceAnimationMode.Continuous,
      priceLineColor: C.cyan, priceLineStyle: LineStyle.Dotted,
      visible: false,
      crosshairMarkerVisible: true,
    })

    chartRef.current = chart
    candleRef.current = candleSeries
    areaRef.current = areaSeries
    markersRef.current = createSeriesMarkers(candleSeries, [])

    const ro = new ResizeObserver((entries) => {
      const { width, height } = entries[0].contentRect
      chart.applyOptions({ width, height })
    })
    ro.observe(containerRef.current)

    return () => { ro.disconnect(); chart.remove() }
  }, [])

  // ── Tab switching ────────────────────────────────────────────────────────
  useEffect(() => {
    candleRef.current?.applyOptions({ visible: tab !== 'live' })
    areaRef.current?.applyOptions({ visible: tab === 'live' })
    chartRef.current?.timeScale().applyOptions({ secondsVisible: tab === 'live' })
    liveCandle.current = null  // slot flooring differs per timeframe
  }, [tab])

  // ── 1MIN / 15MIN candles — fetched from Binance REST on tab switch ───────
  useEffect(() => {
    if (tab !== 'c1' && tab !== 'c15' || !candleRef.current) return
    const tf = TF[tab]
    let alive = true
    areaRef.current?.setData([])
    fetch(`${BINANCE_REST}?symbol=BTCUSDT&interval=${tf.interval}&limit=${tf.limit}`)
      .then((r) => r.json())
      .then((ks: unknown[][]) => {
        if (!alive || !candleRef.current || !Array.isArray(ks)) return
        const data = ks.map((k) => ({
          time: ((Number(k[0]) / 1000) + TZ_SHIFT) as UTCTimestamp,
          open: parseFloat(String(k[1])), high: parseFloat(String(k[2])),
          low: parseFloat(String(k[3])), close: parseFloat(String(k[4])),
        }))
        candleRef.current.setData(data)
        const ts = chartRef.current?.timeScale()
        ts?.applyOptions({ barSpacing: 9 })
        ts?.scrollToRealTime()
      })
      .catch(() => { /* offline — the forming candle still grows from ticks */ })
    return () => { alive = false }
  }, [tab])

  // ── Closed 5m candles (each candle = one betting round) ─────────────────
  // NOTE the tab dependency: a hidden series still stretches the price scale
  // and time axis (seen live — the PULSO line looked flat inside the candles'
  // $1,600 range). On the live tab the candle data is cleared entirely and
  // restored (with re-zoom) when switching back.
  const prevTabRef = useRef<Tab>('c5')
  useEffect(() => {
    if (!candleRef.current) return
    const ts = chartRef.current?.timeScale()
    if (tab === 'live') {
      // Candles must not contribute their 5-min time points to the live
      // (per-second) scale — clear them entirely while on the pulse tab.
      candleRef.current.setData([])
      prevTabRef.current = tab
      return
    }
    if (tab !== 'c5') { prevTabRef.current = tab; return }  // c1/c15 fed by REST effect
    // CANDLES TAB. Critical: wipe the area series' data. Both series share ONE
    // time scale, and lightweight-charts positions bars by INDEX. The area
    // line holds hundreds of PER-SECOND points; left in place they dominate
    // the index spacing and crush all 50 five-minute candles into a sliver on
    // the far left with a huge empty gap to the right (the bug seen on screen).
    areaRef.current?.setData([])
    if (!candles.length) { prevTabRef.current = tab; return }
    // Dedupe by slot time (keep the LAST entry — most recent data wins).
    const bySlot = new Map<number, { time: UTCTimestamp; open: number; high: number; low: number; close: number }>()
    for (const c of candles) {
      const t = toSlotTime(c.timestamp)
      const bar = {
        time: t,
        open: parseFloat(c.open), high: parseFloat(c.high),
        low: parseFloat(c.low), close: parseFloat(c.close),
      }
      if (isFinite(bar.open)) bySlot.set(t as number, bar)
    }
    const data = [...bySlot.values()].sort((a, b) => (a.time as number) - (b.time as number))
    if (!data.length) { prevTabRef.current = tab; return }
    // Keep the in-progress live candle on top of the closed history
    if (liveCandle.current && liveCandle.current.time > data[data.length - 1].time) {
      data.push(liveCandle.current)
    }
    candleRef.current.setData(data)
    // Fixed zoom (bar width in px) + follow the right edge. barSpacing keeps a
    // constant candle size; scrollToRealTime pins the view to the newest bar so
    // the chart advances on its own as each 5-min candle closes and the forming
    // one grows — the "moves by itself" feel. Re-applied on first load and when
    // returning from another tab (whose time range differs).
    if (!seededRef.current || prevTabRef.current !== 'c5') {
      seededRef.current = true
      ts?.applyOptions({ barSpacing: 9 })
      ts?.scrollToRealTime()
    }
    prevTabRef.current = tab
  }, [candles, tab])

  // ── Live tick → in-progress candle (candles tab) OR pulse line (live tab) ─
  // Only the ACTIVE tab's series is fed, so the inactive series never pushes
  // points onto the shared time scale (see the setData effect for why).
  useEffect(() => {
    if (!btcTick?.price) return
    const price = btcTick.price
    const tsSec = Math.floor(new Date(btcTick.ts).getTime() / 1000) + TZ_SHIFT

    if (tab === 'live') {
      try { areaRef.current?.update({ time: tsSec as UTCTimestamp, value: price }) } catch { /* dup */ }
      return
    }

    // Candle tabs: grow the forming candle tick-by-tick at the ACTIVE
    // timeframe (1m/5m/15m flooring)
    const tfSec = TF_SEC[tab]
    const slot = (Math.floor(tsSec / tfSec) * tfSec) as UTCTimestamp
    const lc = liveCandle.current
    const isNewSlot = !lc || lc.time !== slot
    if (isNewSlot) {
      liveCandle.current = { time: slot, open: price, high: price, low: price, close: price }
    } else {
      lc!.high = Math.max(lc!.high, price)
      lc!.low = Math.min(lc!.low, price)
      lc!.close = price
    }
    try { candleRef.current?.update(liveCandle.current!) } catch { /* out-of-order tick */ }
    // Re-pin the view to the newest bar whenever a new 5-min round begins —
    // without this, one manual scroll (or an HMR reload) left the chart
    // permanently stuck in the past ("no se mueve solo").
    if (isNewSlot) {
      try { chartRef.current?.timeScale().scrollToRealTime() } catch { /* chart gone */ }
    }
  }, [btcTick, tab])

  // ── Seed the PULSO line from tick history whenever the live tab opens ─────
  useEffect(() => {
    if (tab !== 'live' || !areaRef.current || btcTickHistory.length < 2) return
    const seen = new Set<number>()
    const data = btcTickHistory
      .map((t) => ({ time: Math.floor(new Date(t.ts).getTime() / 1000) + TZ_SHIFT, value: t.price }))
      .filter((d) => { if (seen.has(d.time)) return false; seen.add(d.time); return true })
      .sort((a, b) => a.time - b.time)
      .map((d) => ({ time: d.time as UTCTimestamp, value: d.value }))
    areaRef.current.setData(data)
    chartRef.current?.timeScale().scrollToRealTime()
  }, [tab, btcTickHistory])

  // ── "Precio a vencer" line (the price BTC must beat this round) ──────────
  useEffect(() => {
    const open = market?.opening_btc_price
    if (priceLineRef.current) { candleRef.current?.removePriceLine(priceLineRef.current); priceLineRef.current = null }
    if (areaPriceLineRef.current) { areaRef.current?.removePriceLine(areaPriceLineRef.current); areaPriceLineRef.current = null }
    if (!open) return
    const opts = {
      price: open, color: C.yellow, lineWidth: 1 as const,
      lineStyle: LineStyle.Dashed, axisLabelVisible: true, title: 'A VENCER',
    }
    priceLineRef.current = candleRef.current?.createPriceLine(opts) ?? null
    areaPriceLineRef.current = areaRef.current?.createPriceLine(opts) ?? null
  }, [market?.opening_btc_price])

  // ── Bet markers on the candles (▲ apostó a SUBE / ▼ a BAJA + resultado) ──
  useEffect(() => {
    if (!markersRef.current) return
    // Bet markers only make sense on the 5MIN frame (one candle = one round)
    if (tab !== 'c5') { markersRef.current.setMarkers([]); return }
    // Only mark rounds whose candle is actually LOADED — restored history
    // spans days, and lightweight-charts piles markers for missing bars into
    // a floating column at the chart's left edge (seen live), wrecking the
    // price autoscale in the process.
    const firstBar = candles.length ? (toSlotTime(candles[0].timestamp) as number) : Infinity
    const seen = new Set<number>()
    const markers: SeriesMarker<Time>[] = []
    for (const r of tradeResolutions) {
      // resolution fires just after the slot ends → the bet lived in the PREVIOUS slot
      const t = (Math.floor(new Date(r.ts).getTime() / 1000 / 300) - 1) * 300 + TZ_SHIFT
      if (t < firstBar || seen.has(t)) continue
      seen.add(t)
      markers.push({
        time: t as UTCTimestamp,
        position: r.side === 'YES' ? 'belowBar' : 'aboveBar',
        shape: r.side === 'YES' ? 'arrowUp' : 'arrowDown',
        color: r.won ? C.green : C.red,
        text: `${r.won ? '✓' : '✗'}$${Math.abs(r.pnl).toFixed(0)}`,
        size: 1,
      })
    }
    // bet currently in play (no resolution yet)
    const open = trades[0]
    if (open && market && open.market_id === market.market_id && ['paper', 'filled'].includes(open.status)) {
      const t = toSlotTime(open.timestamp) as number
      if (t >= firstBar) {
        markers.push({
          time: t as UTCTimestamp,
          position: open.side === 'YES' ? 'belowBar' : 'aboveBar',
          shape: open.side === 'YES' ? 'arrowUp' : 'arrowDown',
          color: C.yellow,
          text: `$${parseFloat(open.filled_amount).toFixed(0)}`,
          size: 1,
        })
      }
    }
    markers.sort((a, b) => (a.time as number) - (b.time as number))
    markersRef.current.setMarkers(markers)
  }, [tradeResolutions, trades, market, candles, tab])

  // ── Big live price readout ───────────────────────────────────────────────
  const prevPrice = useRef<number>(0)
  const [dir, setDir] = useState<'up' | 'down'>('up')
  useEffect(() => {
    if (!btcTick) return
    setDir(btcTick.price >= prevPrice.current ? 'up' : 'down')
    prevPrice.current = btcTick.price
  }, [btcTick])
  const pct24 = btcTick?.change_pct_24h ?? 0

  return (
    <div className="panel relative">
      <div className="panel-header">
        <span className="flex items-center gap-1.5">
          ₿ BITCOIN EN VIVO
          <InfoTooltip text="Cada vela representa una ronda de apuesta de 5 minutos: verde si el precio subió, roja si bajó. La línea amarilla punteada es el precio que BTC debe superar esta ronda. Las flechas marcan las apuestas del sistema y su resultado." />
        </span>
        <span className="flex items-center gap-1">
          <TabBtn active={tab === 'c1'} onClick={() => setTab('c1')}>1 MIN</TabBtn>
          <TabBtn active={tab === 'c5'} onClick={() => setTab('c5')}>5 MIN · RONDAS</TabBtn>
          <TabBtn active={tab === 'c15'} onClick={() => setTab('c15')}>15 MIN</TabBtn>
          <TabBtn active={tab === 'live'} onClick={() => setTab('live')}>PULSO</TabBtn>
        </span>
      </div>

      {/* Hero price — the number the user loves watching move */}
      <div className="absolute top-9 left-3 z-10 pointer-events-none">
        <div
          className="text-[28px] leading-none font-bold transition-colors duration-150"
          style={{ color: dir === 'up' ? C.green : C.red, textShadow: '0 2px 12px rgba(0,0,0,0.5)' }}
        >
          {btcTick ? '$' + btcTick.price.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : '—'}
        </div>
        <div className="text-[10px] mt-1" style={{ color: pct24 >= 0 ? C.green : C.red }}>
          {pct24 >= 0 ? '▲' : '▼'} {Math.abs(pct24).toFixed(2)}% en 24h
          <span className="text-[var(--text-muted)]"> · Binance</span>
        </div>
      </div>

      {/* Same indigo as the chart canvas so the whole pane reads as one surface */}
      <div ref={containerRef} className="flex-1 min-h-0" style={{ background: '#12162a' }} />
    </div>
  )
}

function TabBtn({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      onClick={onClick}
      className="px-2 py-0.5 rounded text-[8px] font-bold tracking-wider transition-all"
      style={active
        ? { background: 'rgba(137,221,255,0.12)', color: 'var(--cyan)', border: '1px solid var(--cyan)' }
        : { color: 'var(--text-muted)', border: '1px solid var(--border)' }}
    >
      {children}
    </button>
  )
}
