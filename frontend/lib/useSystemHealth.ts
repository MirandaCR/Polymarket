'use client'
import { useEffect } from 'react'
import { useMirofishStore } from './store'

const API_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8888'

// Polls REST endpoints that don't change fast enough to need a WS event —
// training data progress and live-trading readiness diagnostics.
export function useSystemHealth() {
  const setTrainingStatus = useMirofishStore(s => s.setTrainingStatus)
  const setLiveCheck = useMirofishStore(s => s.setLiveCheck)

  useEffect(() => {
    let cancelled = false

    async function poll() {
      try {
        const [trainingRes, liveRes] = await Promise.all([
          fetch(`${API_URL}/training-status`),
          fetch(`${API_URL}/live-check`),
        ])
        if (cancelled) return
        if (trainingRes.ok) setTrainingStatus(await trainingRes.json())
        if (liveRes.ok) setLiveCheck(await liveRes.json())
      } catch { /* backend unreachable — keep last known state */ }
    }

    poll()
    const id = setInterval(poll, 15000)
    return () => { cancelled = true; clearInterval(id) }
  }, [setTrainingStatus, setLiveCheck])
}
