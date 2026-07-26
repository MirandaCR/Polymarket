// Maps a real timestamp to an x-coordinate on a scrolling time window ending
// "now" — the key difference from index-based positioning (x = i/(N-1)*W):
// with index-based x, every new data point re-buckets ALL prior points'
// x-coordinates, so charts only visibly change the instant new data lands
// (looking static, then jumping). With time-based x, `now` advances every
// animation frame regardless of whether new data has arrived, so the whole
// chart continuously drifts left in real time — exactly what "live" should
// look like.
export function timeX(ts: number, now: number, windowMs: number, chartW: number, padL: number): number {
  const age = now - ts
  return padL + chartW * (1 - age / windowMs)
}

// True if the point has scrolled past the left edge and can be skipped.
export function isOffscreen(ts: number, now: number, windowMs: number): boolean {
  return now - ts > windowMs
}
