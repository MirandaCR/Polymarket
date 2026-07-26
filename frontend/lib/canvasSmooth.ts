// Minimal path-drawing surface shared by CanvasRenderingContext2D and Path2D —
// lets smoothPath draw into either without a type cast.
interface PathTarget {
  moveTo(x: number, y: number): void
  lineTo(x: number, y: number): void
  quadraticCurveTo(cpx: number, cpy: number, x: number, y: number): void
}

// Draws a smooth curve through a series of points instead of straight
// segments (ctx.lineTo) — straight segments between sparse data points is
// what makes a live chart look "robotic"/stepped. Uses quadratic bezier
// through midpoints, a cheap standard trick that looks like a proper spline.
export function smoothPath(
  ctx: PathTarget,
  points: { x: number; y: number }[],
): void {
  if (points.length < 2) {
    if (points.length === 1) ctx.moveTo(points[0].x, points[0].y)
    return
  }
  ctx.moveTo(points[0].x, points[0].y)
  for (let i = 1; i < points.length - 1; i++) {
    const midX = (points[i].x + points[i + 1].x) / 2
    const midY = (points[i].y + points[i + 1].y) / 2
    ctx.quadraticCurveTo(points[i].x, points[i].y, midX, midY)
  }
  const last = points[points.length - 1]
  ctx.lineTo(last.x, last.y)
}

// A soft pulsing halo around a point — makes the "latest live value" marker
// on a chart read as alive/breathing rather than a static dot.
export function drawPulse(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  color: string,
  phase: number, // 0..1, loops continuously
): void {
  const radius = 3 + phase * 6
  const alpha = (1 - phase) * 0.35
  ctx.beginPath()
  ctx.arc(x, y, radius, 0, Math.PI * 2)
  ctx.fillStyle = color + Math.round(alpha * 255).toString(16).padStart(2, '0')
  ctx.fill()
  ctx.beginPath()
  ctx.arc(x, y, 3, 0, Math.PI * 2)
  ctx.fillStyle = color
  ctx.fill()
}
