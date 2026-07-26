'use client'
import { useEffect, useRef } from 'react'

// Runs `callback(deltaMs)` every animation frame until unmounted — the base
// primitive for anything that should animate continuously (smooth countdown
// rings, easing number transitions, breathing pulses) instead of only
// redrawing when new data arrives, which looks stepped/robotic.
export function useAnimationFrame(callback: (deltaMs: number) => void) {
  const callbackRef = useRef(callback)
  useEffect(() => {
    callbackRef.current = callback
  })

  useEffect(() => {
    let raf: number
    let last = performance.now()
    function loop(now: number) {
      const delta = now - last
      last = now
      callbackRef.current(delta)
      raf = requestAnimationFrame(loop)
    }
    raf = requestAnimationFrame(loop)
    return () => cancelAnimationFrame(raf)
  }, [])
}

// Eases a displayed number toward a target value over time (exponential
// smoothing) instead of snapping instantly — makes price/pnl ticks feel
// like they're flowing rather than teleporting.
export function smoothStep(current: number, target: number, deltaMs: number, halfLifeMs = 220): number {
  if (!isFinite(current)) return target
  const factor = 1 - Math.pow(0.5, deltaMs / halfLifeMs)
  return current + (target - current) * factor
}
