// Palenight palette — single source of truth.
// DOM elements use the CSS custom properties in globals.css (var(--green) etc).
// Canvas contexts can't read CSS vars, so they import these hex values directly.
// Keep both in sync.
export const theme = {
  bg: '#292D3E',
  bgCard: '#1b1e2b',
  bgCard2: '#232738',
  border: '#3b3f58',
  borderBright: '#4e5579',
  green: '#c3e88d',
  greenDim: '#9ccc65',
  red: '#f07178',
  blue: '#82aaff',
  purple: '#c792ea',
  cyan: '#89ddff',
  orange: '#f78c6c',
  yellow: '#ffcb6b',
  text: '#a6accd',
  textDim: '#767c9d',
  textMuted: '#676e95',
} as const

export type ThemeColor = keyof typeof theme
